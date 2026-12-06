import { resolve } from 'node:path'
import * as Vue from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'

const file = resolve(import.meta.dirname, '../HomeRail.vue')

afterEach(() => { vi.unstubAllGlobals() })

describe('HomeRail', () => {
  it('is a labelled, keyboard-focusable region around its cards with edge fade support', async () => {
    const html = await renderShared(file, { label: 'ابدأ بالأهم' }, { default: () => Vue.h('div', 'card') })
    expect(html).toMatch(/role="region"/)
    expect(html).toContain('tabindex="0"')
    expect(html).toContain('aria-label="ابدأ بالأهم"')
    expect(html).toContain('snap-x')
    expect(html).toMatch(/role="region"[^>]*class="[^"]*\bitems-stretch\b/)
    expect(html).toContain('liwan-scroll-fade-x')
    expect(html).toContain('card')
  })

  it('updates scroll controls and edge fades when slot children change, and disconnects observers on unmount', async () => {
    let triggerMutation: (() => void) | undefined
    const disconnectMutation = vi.fn()
    const observeMutation = vi.fn()
    vi.stubGlobal('MutationObserver', class {
      constructor(cb: () => void) { triggerMutation = cb }
      observe = observeMutation
      disconnect = disconnectMutation
    })
    vi.stubGlobal('getComputedStyle', () => ({ direction: 'rtl' }))

    const railWidth = { scrollWidth: 900, clientWidth: 400, scrollLeft: 0 }
    const count = Vue.ref(4)
    const Rail = loadShared(file, { stubs: DEFAULT_STUBS })
    const app = hostRenderer.createApp(Vue.defineComponent({
      render: () => Vue.h(Rail, { label: 'تطبيقاتك' }, {
        default: () => Array.from({ length: count.value }, (_, i) => Vue.h('div', { key: i }, `card-${i}`)),
      }),
    }))
    for (const [name, stub] of Object.entries(DEFAULT_STUBS)) app.component(name, stub)
    const host = createHostNode()
    app.mount(host)

    const region = findNode(host, node => node.props.role === 'region')! as ReturnType<typeof createHostNode> & { scrollWidth: number; clientWidth: number; scrollLeft: number }
    Object.assign(region, railWidth)
    expect(observeMutation).toHaveBeenCalledTimes(1)
    expect(Vue.toRaw(observeMutation.mock.calls[0]?.[0])).toBe(region)
    expect(observeMutation.mock.calls[0]?.[1]).toEqual({ childList: true })

    // Initial overflow -> next control visible, left fade active (RTL).
    triggerMutation?.()
    await Vue.nextTick()
    expect(findNode(host, node => node.props['data-testid'] === 'home-rail-next')).toBeDefined()
    expect(region.props.style).toEqual({ '--tabs-fade-l': '36px', '--tabs-fade-r': '0px' })

    // Category switch shrinks cards to fit without overflow -> scroll buttons and fades clear immediately.
    region.scrollWidth = 350
    count.value = 1
    await Vue.nextTick()
    await Vue.nextTick()
    expect(findNode(host, node => node.props['data-testid'] === 'home-rail-next')).toBeUndefined()
    expect(findNode(host, node => node.props['data-testid'] === 'home-rail-prev')).toBeUndefined()
    expect(region.props.style).toEqual({ '--tabs-fade-l': '0px', '--tabs-fade-r': '0px' })

    app.unmount()
    expect(disconnectMutation).toHaveBeenCalledOnce()
  })
})
