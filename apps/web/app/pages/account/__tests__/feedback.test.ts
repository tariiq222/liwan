import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import * as recordListOrigin from '../../../utils/recordListOrigin'

const file = resolve(import.meta.dirname, '../feedback.vue')
const messages = { 'account.feedback.title': 'طلب دعم فني', 'account.feedback.description': 'وصف', 'nav.account': 'حسابي', 'help.title': 'مركز المساعدة' }
const tag = (name: string) => Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('div', { ...attrs, 'data-stub': name }, slots.default?.()) })

function mountPage(state: { configured: boolean; configLoading: boolean }, query: Record<string, string> = {}) {
  const stubs = {
    ...DEFAULT_STUBS,
    SharedPageContainer: tag('container'), SharedPageHeader: tag('header'),
    SharedLoadingSkeleton: tag('loading'), SharedNotFoundState: tag('not-found'),
  }
  const modules = {
    '@/utils/recordListOrigin': recordListOrigin,
    '@/components/account/FeedbackForm.vue': { __esModule: true, default: tag('form') },
    '@/composables/useHelpdeskRequest': { useHelpdeskRequest: () => ({ configured: Vue.ref(state.configured), configLoading: Vue.ref(state.configLoading) }) },
  }
  const app = hostRenderer.createApp(loadShared(file, { messages, stubs, modules, globals: { useRoute: () => ({ query }) } }))
  for (const [name, component] of Object.entries({ ...stubs, FeedbackForm: tag('form') })) app.component(name, component)
  const host = createHostNode()
  app.mount(host)
  const find = (name: string) => findNode(host, node => node.props['data-stub'] === name)
  return Object.assign((name: string) => Boolean(find(name)), { props: (name: string) => find(name)!.props })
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
  it.each([
    ['the help page it was opened from', { returnTo: '/help' }, '/help', 'مركز المساعدة'],
    ['the account when opened from the menu or directly', {}, '/account', 'حسابي'],
    ['the account for an origin it does not accept', { returnTo: '//example.com/help' }, '/account', 'حسابي'],
  ] as [string, Record<string, string>, string, string][])('goes back to %s, with a form or without a desk', (_, query, to, label) => {
    for (const [configured, target] of [[true, 'header'], [false, 'header'], [false, 'not-found']] as const) {
      const page = mountPage({ configured, configLoading: false }, query)
      expect(page.props(target)).toMatchObject({ 'back-to': to, 'back-label': label })
    }
  })
})
