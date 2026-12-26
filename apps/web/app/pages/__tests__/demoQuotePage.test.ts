import { resolve } from 'node:path'
import * as Vue from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import * as loginFlow from '../../components/auth/loginFlow'
import * as tenantSuspension from '../../utils/tenantSuspension'

const apps: Array<() => void> = []
afterEach(() => {
  apps.splice(0).forEach(stop => stop())
  vi.unstubAllGlobals()
  tenantSuspension.clearSessionEnd()
  tenantSuspension.onSessionEnd(() => {})
})

const settle = async () => { await new Promise(done => setTimeout(done, 0)); await Vue.nextTick() }
const pass = (tag: string) => Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h(tag, slots.default?.()) })
const UnsavedChanges = Vue.defineComponent({ props: { dirty: Boolean }, setup: props => () => Vue.h('unsaved', { dirty: props.dirty }) })
const Textarea = Vue.defineComponent({
  inheritAttrs: false,
  props: { modelValue: String },
  emits: ['update:modelValue'],
  setup: (props, { attrs, emit }) => () => Vue.h('textarea', { ...attrs, value: props.modelValue, onType: (value: string) => emit('update:modelValue', value) }),
})

function open(fetch: (url: string, options?: unknown) => Promise<unknown>, hydrated = true, vendorSupport = false) {
  const $fetch = vi.fn(fetch)
  vi.stubGlobal('window', {})
  vi.stubGlobal('$fetch', $fetch)
  const Page = loadShared(resolve(import.meta.dirname, '../demo/quote.vue'), {
    hydrated,
    modules: { '~/components/auth/loginFlow': loginFlow, '~/utils/tenantSuspension': tenantSuspension },
    globals: { definePageMeta: () => {}, useCustomerCapabilities: () => ({ vendorSupport: Vue.ref(vendorSupport) }) },
  })
  const app = hostRenderer.createApp(Page)
  const stubs = {
    ...DEFAULT_STUBS, SharedPageContainer: pass('div'), SharedPageHeader: pass('header'), SharedFormSection: pass('section'),
    SharedFormActions: pass('footer'), UFormField: pass('label'), UTextarea: Textarea, SharedUnsavedChanges: UnsavedChanges,
  }
  for (const [tag, component] of Object.entries(stubs)) app.component(tag, component)
  const root = createHostNode()
  app.mount(root)
  apps.push(() => app.unmount())
  const node = (type: string) => findNode(root, candidate => candidate.type === type)
  const alert = () => findNode(root, candidate => candidate.type === 'p' && /^(demo|errors|auth)\./.test(candidate.text ?? ''))?.text
  return {
    $fetch, root, node, alert,
    type: async (value: string) => { (node('textarea')!.props.onType as (text: string) => void)(value); await Vue.nextTick() },
    send: async () => { (node('form')!.props.onSubmit as (event: { preventDefault(): void }) => void)({ preventDefault: () => {} }); await settle() },
  }
}
const findText = (root: ReturnType<typeof createHostNode>, text: string) => findNode(root, candidate => candidate.text === text)
const answers = async (url: string) => (url === '/api/commercial/csrf' ? { token: 'csrf-token' } : { status: 'received' })
const refuses = (statusCode: number, code: string) => async (url: string) => {
  if (url === '/api/commercial/csrf') return { token: 'csrf-token' }
  throw { statusCode, data: { statusCode, data: { code } } }
}

describe('/demo/quote', () => {
  it('sends the message with a fresh CSRF token and confirms that the team will be in touch', async () => {
    const view = open(answers)
    await view.type('  نحتاج عرضًا  ')
    expect(view.node('unsaved')!.props.dirty).toBe(true)
    await view.send()
    expect(view.$fetch.mock.calls).toEqual([
      ['/api/commercial/csrf'],
      ['/api/commercial/demo/quote', { method: 'POST', body: { message: 'نحتاج عرضًا' }, headers: { 'x-liwan-csrf': 'csrf-token' }, retry: 0 }],
    ])
    expect(view.alert()).toBe('demo.quote.received')
    expect(view.node('form')).toBeUndefined()
  })

  it('shows vendor support why in place of the form', () => {
    const view = open(answers, true, true)
    expect(view.alert()).toBe('demo.quote.support.title')
    expect(findText(view.root, 'demo.quote.support.description')).toBeDefined()
    for (const absent of ['form', 'textarea', 'button']) expect(view.node(absent)).toBeUndefined()
  })

  it('takes a request with no message, and caps the message at 2000 characters', async () => {
    const view = open(answers)
    expect(view.node('textarea')!.props.maxlength).toBe(2000)
    expect(view.node('unsaved')!.props.dirty).toBe(false)
    await view.send()
    expect(view.$fetch).toHaveBeenLastCalledWith('/api/commercial/demo/quote', expect.objectContaining({ body: {} }))
  })

  it('sends nothing before the page has hydrated', async () => {
    const view = open(answers, false)
    expect(view.node('button')!.props.disabled).toBe(true)
    await view.send()
    expect(view.$fetch).not.toHaveBeenCalled()
  })

  it.each([
    [401, 'session_required', 'errors.api.unauthorized'],
    [401, 'unauthorized', 'errors.api.unauthorized'],
    [403, 'csrf_failed', 'demo.quote.refused'],
    [403, 'cross_site_request', 'demo.quote.refused'],
    [404, 'not_found', 'auth.demoExpired'],
    [422, 'validation_failed', 'demo.quote.invalid'],
    [429, 'rate_limited', 'errors.api.rateLimited'],
    [503, 'unavailable', 'errors.api.unavailable'],
  ])('keeps the draft and explains a %s %s', async (statusCode, code, message) => {
    const view = open(refuses(statusCode, code))
    await view.type('draft')
    await view.send()
    expect(view.alert()).toBe(message)
    expect(view.node('textarea')!.props.value).toBe('draft')
    expect(view.node('unsaved')!.props.dirty).toBe(true)
  })

  it('reports an expired demo like any other, shows no local error and lets the redirect leave', async () => {
    const ended = vi.fn()
    tenantSuspension.onSessionEnd(ended)
    const view = open(refuses(403, 'demo_expired'))
    await view.type('draft')
    await view.send()
    expect(ended).toHaveBeenCalledWith('demo_expired')
    expect(view.alert()).toBeUndefined()
    expect(view.node('unsaved')!.props.dirty).toBe(false)
  })
})
