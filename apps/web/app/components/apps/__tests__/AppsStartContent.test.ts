import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { DEFAULT_STUBS, loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'

const file = resolve(import.meta.dirname, '../AppsStartContent.vue')
const SharedLinkCard = Vue.defineComponent({
  inheritAttrs: false,
  props: { to: { type: String, default: '' }, title: { type: String, default: '' } },
  setup: (props, { attrs }) => () => Vue.h('a', { ...attrs, href: props.to }, props.title),
})
const messages = { 'appStart.attention': 'يحتاج انتباهك', 'appStart.start': 'ابدأ من هنا', page: 'الطلبات', create: 'طلب جديد' }
const row = (id: string, tone: 'urgent' | 'normal' = 'normal') => ({ id, label: `بند ${id}`, to: `/r/${id}`, tone, module: 'operations', work: 'decide' as const, caption: 'غدًا' })
const card = (to: string, labelKey: string) => ({ id: to, labelKey, icon: 'i-lucide-files' as const, to })
const stubs = {
  ...DEFAULT_STUBS,
  SharedLinkCard,
  USkeleton: Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('div', attrs) }),
  SharedErrorState: Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('div', attrs) }),
}
const modules = { '@/components/home/HomeSection.vue': { __esModule: true, default: loadShared(resolve(import.meta.dirname, '../../home/HomeSection.vue'), { messages }) } }
const render = (props: Record<string, unknown>) => renderShared(file, props, {}, { messages, stubs, modules })

describe('AppsStartContent', () => {
  it('shows the attention rows above the start links', async () => {
    const html = await render({ attention: [row('a', 'urgent'), row('b')], cards: [card('/operations', 'page')], creates: [card('/operations/new', 'create')] })
    expect(html.match(/data-testid="app-start-attention-row"/g)).toHaveLength(2)
    expect(html).toContain('to="/r/a"')
    expect(html).toContain('غدًا')
    expect(html.indexOf('يحتاج انتباهك')).toBeLessThan(html.indexOf('ابدأ من هنا'))
    expect(html).toContain('href="/operations"')
    expect(html).toContain('href="/operations/new"')
    expect(html.match(/data-testid="app-start-card"/g)).toHaveLength(1)
    expect(html.match(/data-testid="app-start-create"/g)).toHaveLength(1)
  })

  it('hides the attention section when nothing needs attention', async () => {
    const html = await render({ attention: [], cards: [card('/operations', 'page')], creates: [] })
    expect(html).not.toContain('app-start-attention')
    expect(html).not.toContain('يحتاج انتباهك')
    expect(html).toContain('ابدأ من هنا')
  })

  it('hides the start section when there are no links', async () => {
    expect(await render({ attention: [row('a')], cards: [], creates: [] })).not.toContain('app-start-links')
  })

  it('renders loading skeletons and error state for attention when pending or failed', async () => {
    const loading = await render({ attention: [], attentionPending: true, cards: [], creates: [] })
    expect(loading).toContain('data-testid="app-start-attention-loading"')
    expect(loading.match(/data-slot="sadu-loader"/g)).toHaveLength(1)
    expect(loading.match(/role="status"/g)).toHaveLength(1)
    const failed = await render({ attention: [], attentionFailed: true, cards: [], creates: [] })
    expect(failed).toContain('data-testid="app-start-attention-error"')
  })
})
