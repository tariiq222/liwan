import { resolve } from 'node:path'
import { loadShared } from '@liwan/ui/test/helpers/renderShared'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createSSRApp, defineComponent, h, nextTick, onMounted, ref, type App } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import InvoicePrintControl from '../InvoicePrintControl.vue'

const KEY = 'liwan.invoice-print-paper.v1'
type Item = { label: string; href: string; target: string; rel: string; external: boolean; onSelect: () => void }
const button = defineComponent({ props: ['label', 'href', 'disabled'], setup: (props, { attrs }) => () => h(props.href ? 'a' : 'button', { ...attrs, href: props.href, disabled: props.disabled || undefined }, props.label) })
let items: Item[] = []
const dropdown = defineComponent({ props: ['items'], setup: (props, { slots }) => () => {
  items = props.items as Item[]
  return h('div', [...slots.default?.() ?? [], ...slots['content-bottom']?.() ?? []])
} })
const group = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
const disposals: (() => void)[] = []
function storage() {
  const values = new Map<string, string>()
  return { getItem: vi.fn((key: string) => values.get(key) ?? null), setItem: vi.fn((key: string, value: string) => values.set(key, value)), values }
}
function configure(app: App) {
  app.component('UButton', button).component('UFieldGroup', group).component('UDropdownMenu', dropdown)
  return app
}
async function mount() {
  const root = createHostNode()
  const client = loadShared(resolve(import.meta.dirname, '../InvoicePrintControl.vue'), { globals: { useHydrated: () => { const ready = ref(false); onMounted(() => { ready.value = true }); return ready }, useI18n: () => ({ t: (key: string, params?: { paper: string }) => params ? `${key}:${params.paper}` : key }) } })
  const app = configure(hostRenderer.createApp(client, { pdfHref: '/api/v1/finance/invoices/9/pdf' }))
  app.mount(root)
  disposals.push(() => app.unmount())
  await nextTick()
  return () => findNode(root, node => node.props['data-testid'] === 'finance-invoice-print')!
}

beforeEach(() => {
  vi.stubGlobal('useI18n', () => ({ t: (key: string, params?: { paper: string }) => params ? `${key}:${params.paper}` : key }))
  vi.stubGlobal('useHydrated', () => { const ready = ref(false); onMounted(() => { ready.value = true }); return ready })
  vi.stubGlobal('localStorage', storage())
})
afterEach(() => { disposals.splice(0).forEach(dispose => dispose()); vi.unstubAllGlobals() })

describe('invoice paper on this browser', () => {
  it('renders A4 in SSR without touching browser storage and disables the menu before hydration', async () => {
    const html = await renderToString(configure(createSSRApp(InvoicePrintControl, { pdfHref: '/api/v1/finance/invoices/9/pdf' })))
    expect(html).toContain('paper=a4&amp;inline=1')
    expect(html).toMatch(/<button[^>]*disabled/)
    expect(html).toContain('financeDocuments.print.hint')
    expect(localStorage.getItem).not.toHaveBeenCalled()
    expect(localStorage.setItem).not.toHaveBeenCalled()
  })

  it('defaults to A4 and offers three native same-origin new-tab links and the printer tip', async () => {
    const print = await mount()
    expect(print().props.href).toBe('/api/v1/finance/invoices/9/pdf?paper=a4&inline=1')
    expect(print().props.target).toBe('_blank')
    expect(items.map(item => item.href)).toEqual(['a4', '80', '58'].map(paper => `/api/v1/finance/invoices/9/pdf?paper=${paper}&inline=1`))
    expect(items.every(item => item.target === '_blank' && item.rel === 'noopener' && item.external)).toBe(true)
    expect(print().props.disabled).toBeUndefined()
  })

  it('saves only the chosen enum, reprints that size, and restores it after reload', async () => {
    const print = await mount()
    items[1]!.onSelect()
    await nextTick()
    expect(localStorage.setItem).toHaveBeenCalledWith(KEY, '80')
    expect(print().props.href).toContain('paper=80&inline=1')
    expect(print().text).toContain('financeDocuments.print.paper.80')
    const reloaded = await mount()
    expect(reloaded().props.href).toContain('paper=80&inline=1')
    items[2]!.onSelect()
    await nextTick()
    expect(reloaded().props.href).toContain('paper=58&inline=1')
  })

  it.each(['a4', '80', '58'])('selects %s without cancelling native navigation', async (paper) => {
    const print = await mount()
    const choice = items.find(item => item.href.includes(`paper=${paper}&`))!
    expect(choice.onSelect()).toBeUndefined()
    await nextTick()
    expect(print().props.href).toBe(choice.href)
    expect(localStorage.setItem).toHaveBeenCalledExactlyOnceWith(KEY, paper)
  })

  it('keeps browser preferences independent and never stores a printer destination', async () => {
    await mount()
    items[1]!.onSelect()
    const anotherBrowser = storage()
    vi.stubGlobal('localStorage', anotherBrowser)
    const print = await mount()
    expect(print().props.href).toContain('paper=a4&inline=1')
    expect(anotherBrowser.setItem).not.toHaveBeenCalled()
  })

  it.each(['90', '80mm', '{"paper":"58"}', 'v0:80', '', 'javascript:alert(1)'])('ignores stale or malformed storage %s', async (value) => {
    localStorage.setItem(KEY, value)
    const print = await mount()
    expect(print().props.href).toContain('paper=a4&inline=1')
  })

  it('keeps printing available when browser storage is refused on read and write', async () => {
    vi.stubGlobal('localStorage', { getItem: () => { throw new Error('denied') }, setItem: () => { throw new Error('denied') } })
    const print = await mount()
    expect(print().props.href).toContain('paper=a4&inline=1')
    expect(() => items[2]!.onSelect()).not.toThrow()
    await nextTick()
    expect(print().props.href).toContain('paper=58&inline=1')
  })
})
