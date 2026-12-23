import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'

const file = resolve(import.meta.dirname, '../feedback.vue')
const messages = { 'account.feedback.title': 'أرسل ملاحظة أو مشكلة', 'account.feedback.description': 'وصف', 'nav.account': 'حسابي' }
const tag = (name: string) => Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h('div', { 'data-stub': name }, slots.default?.()) })

function mountPage(state: { configured: boolean; configLoading: boolean }) {
  const stubs = {
    ...DEFAULT_STUBS,
    SharedPageContainer: tag('container'), SharedPageHeader: tag('header'),
    SharedLoadingSkeleton: tag('loading'), SharedNotFoundState: tag('not-found'),
  }
  const modules = {
    '@/components/account/FeedbackForm.vue': { __esModule: true, default: tag('form') },
    '@/composables/useHelpdeskRequest': { useHelpdeskRequest: () => ({ configured: Vue.ref(state.configured), configLoading: Vue.ref(state.configLoading) }) },
  }
  const app = hostRenderer.createApp(loadShared(file, { messages, stubs, modules }))
  for (const [name, component] of Object.entries({ ...stubs, FeedbackForm: tag('form') })) app.component(name, component)
  const host = createHostNode()
  app.mount(host)
  return (name: string) => Boolean(findNode(host, node => node.props['data-stub'] === name))
}

describe('account feedback page', () => {
  it('waits while the desk is being looked up', () => {
    const has = mountPage({ configured: false, configLoading: true })
    expect(has('loading')).toBe(true)
    expect(has('form')).toBe(false)
    expect(has('not-found')).toBe(false)
  })

  it('answers like a missing page when the product has no desk', () => {
    const has = mountPage({ configured: false, configLoading: false })
    expect(has('not-found')).toBe(true)
    expect(has('form')).toBe(false)
  })

  it('shows the form once the desk exists', () => {
    const has = mountPage({ configured: true, configLoading: false })
    expect(has('form')).toBe(true)
    expect(has('not-found')).toBe(false)
    expect(has('loading')).toBe(false)
  })
})
