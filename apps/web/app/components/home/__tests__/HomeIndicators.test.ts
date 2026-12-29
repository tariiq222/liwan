import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { WORK_KINDS, workCountLabel } from '../../../composables/nav/attentionModel'

const file = resolve(import.meta.dirname, '../HomeIndicators.vue')
const NuxtLink = Vue.defineComponent({ inheritAttrs: false, props: { to: { type: String, default: '' } }, setup: (props, { attrs, slots }) => () => Vue.h('a', { ...attrs, href: props.to }, slots.default?.()) })
const messages = { 'home.indicators': 'مؤشراتي', 'home.indicator.execute': 'للتنفيذ', 'home.indicator.decide': 'للقرار', 'home.indicator.follow': 'للمتابعة' }

/** The figure and the label of one card. */
function tile(html: string, kind: string): string[] {
  const card = html.match(new RegExp(`data-testid="home-indicator-${kind}"[\\s\\S]*?</a>`))![0]
  return [card.match(/<b[^>]*>([^<]*)<\/b>/)![1]!, card.match(/<span class="mt-1[^>]*>([^<]*)<\/span>/)![1]!]
}

async function render({ available = true, pending = false, settled, failed = false, capped = [] as string[], counts = { execute: 3, decide: 1, follow: 0 } }: {
  available?: boolean
  pending?: boolean
  settled?: boolean
  failed?: boolean
  capped?: string[]
  counts?: { execute: number; decide: number; follow: number }
} = {}) {
  const hasAnswered = settled ?? !pending
  const grouped = Object.fromEntries(Object.entries(counts).map(([kind, count]) => [kind, Array.from({ length: count }, (_, index) => ({ id: `${kind}${index}` }))]))
  return renderShared(file, {}, {}, {
    messages, stubs: { ...DEFAULT_STUBS, NuxtLink },
    modules: {
      '@/composables/nav/attentionModel': { WORK_KINDS, workCountLabel },
      '@/composables/useMyWork': { useMyWork: () => ({ available: Vue.computed(() => available), grouped: Vue.computed(() => grouped), pending: Vue.computed(() => pending), settled: Vue.computed(() => hasAnswered), failed: Vue.computed(() => failed), cappedKinds: Vue.computed(() => capped) }) },
    },
  })
}

describe('HomeIndicators', () => {
  it('shows the three counts, each linking to its tab of the work page', async () => {
    const html = await render()
    expect(tile(html, 'execute')).toEqual(['3', 'للتنفيذ'])
    expect(tile(html, 'decide')).toEqual(['1', 'للقرار'])
    expect(tile(html, 'follow')).toEqual(['0', 'للمتابعة'])
    expect(html).toContain('href="/work?tab=execute"')
    expect(html).toContain('href="/work?tab=decide"')
    expect(html).toContain('href="/work?tab=follow"')
  })

  it('keeps fully loaded counts exact above the former aggregate limit', async () => {
    const html = await render({ counts: { execute: 133, decide: 38, follow: 0 } })
    expect(tile(html, 'execute')[0]).toBe('133')
    expect(tile(html, 'decide')[0]).toBe('38')
    expect(html).not.toContain('+')
  })

  it('adds a plus to a kind whose provider returned all it may', async () => {
    const html = await render({ capped: ['decide'], counts: { execute: 3, decide: 20, follow: 0 } })
    expect(tile(html, 'decide')[0]).toBe('20+')
    expect(tile(html, 'execute')[0]).toBe('3')
  })

  it('shows a skeleton bar, not a zero, while loading, and a dash when every provider failed', async () => {
    const loading = await render({ pending: true })
    const card = loading.match(/data-testid="home-indicator-execute"[\s\S]*?<\/a>/)![0]
    expect(card).toContain('data-slot="indicator-skeleton"')
    expect(card).not.toMatch(/<b[ >]/)
    expect(loading.match(/data-slot="sadu-loader"/g)).toHaveLength(1)
    expect(loading.match(/role="status"/g)).toHaveLength(1)
    expect(tile(await render({ failed: true }), 'decide')[0]).toBe('—')
  })

  it('fades a figure in when it arrives, and lifts the card on hover with the shared recipe', async () => {
    const html = await render()
    expect(html).toContain('liwan-soft-in')
    expect(html).toContain('liwan-lift')
  })

  it('renders arrived figures as soon as settled is true and shows a subtle updating loader while remaining providers finish', async () => {
    const partial = await render({ pending: true, settled: true, counts: { execute: 5, decide: 0, follow: 1 } })
    expect(tile(partial, 'execute')[0]).toBe('5')
    expect(partial).toContain('data-slot="indicator-updating"')
    expect(partial.match(/data-slot="sadu-loader"/g)).toHaveLength(1)
    expect(partial.match(/role="status"/g)).toHaveLength(1)
    expect(partial).not.toContain('data-slot="indicator-skeleton"')
  })

  it('keeps one figure slot of the figure size as the skeleton becomes the count or the dash', async () => {
    for (const state of [{ pending: true }, {}, { failed: true }]) {
      const html = await render(state)
      expect(html.match(/<div data-slot="indicator-figure" class="[^"]*h-\(--liwan-fs-display\)/g)).toHaveLength(3)
    }
  })

  it('is hidden entirely when the user has no work page or no provider', async () => {
    expect(await render({ available: false })).not.toContain('home-indicators')
  })
})
