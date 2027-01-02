import { resolve } from 'node:path'
import * as Vue from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import { normalizeMobileInput } from '../../composables/useMe'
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

function open(fetch: (url: string, options?: unknown) => Promise<unknown>, hydrated = true, vendorSupport = false) {
  const $fetch = vi.fn(fetch)
  const hydration = Vue.ref(hydrated)
  vi.stubGlobal('window', {})
  vi.stubGlobal('$fetch', $fetch)
  const Page = loadShared(resolve(import.meta.dirname, '../demo/quote.vue'), {
    hydrated,
    modules: { '~/components/auth/loginFlow': loginFlow, '~/utils/tenantSuspension': tenantSuspension, '@/composables/useMe': { normalizeMobileInput } },
    globals: { useHydrated: () => hydration, definePageMeta: () => {}, useCustomerCapabilities: () => ({ vendorSupport: Vue.ref(vendorSupport) }) },
  })
  const app = hostRenderer.createApp(Page)
  const stubs = {
    ...DEFAULT_STUBS, SharedPageContainer: pass('div'), SharedPageHeader: pass('header'),
    SharedFormActions: pass('footer'), SharedFormSection: pass('section'), SharedSubCard: pass('section'), SharedSaduDivider: pass('hr'), SharedBrandWordmark: pass('span'), UFormField: pass('label'),
    UInput: Vue.defineComponent({ props: ['modelValue'], emits: ['update:modelValue'], setup: (props, { attrs, emit }) => () => Vue.h('input', { ...attrs, value: props.modelValue, onInput: (event: { target: { value: string } }) => emit('update:modelValue', event.target.value) }) }),
    URadioGroup: Vue.defineComponent({ props: ['modelValue', 'items'], emits: ['update:modelValue'], setup: (props, { attrs, emit }) => () => Vue.h('fieldset', attrs, props.items.map((item: { value: string, label: string }) => Vue.h('input', { type: 'radio', value: item.value, checked: props.modelValue === item.value, onChange: () => emit('update:modelValue', item.value) }))) }),
  }
  for (const [tag, component] of Object.entries(stubs)) app.component(tag, component)
  const root = createHostNode()
  app.mount(root)
  apps.push(() => app.unmount())
  const node = (type: string) => findNode(root, candidate => candidate.type === type)
  const alert = () => findNode(root, candidate => candidate.type === 'p' && /^(demo|errors|auth)\./.test(candidate.text ?? ''))?.text
  return {
    $fetch, root, node, alert, hydration,
    field: (id: string) => findNode(root, candidate => candidate.props['data-testid'] === `quote-${id}`),
    fill: async (id: string, value: string) => { const field = findNode(root, candidate => candidate.props['data-testid'] === `quote-${id}`)!; (field.props.onInput as (event: unknown) => void)({ target: { value } }); await Vue.nextTick() },
    contact: async (value: string) => { const radio = findNode(root, candidate => candidate.type === 'input' && candidate.props.value === value)!; (radio.props.onChange as () => void)(); await Vue.nextTick() },
    send: async () => { (node('form')!.props.onSubmit as (event: unknown) => void)({ preventDefault() {} }); await settle() },
  }
}
const findText = (root: ReturnType<typeof createHostNode>, text: string) => findNode(root, candidate => candidate.text === text)
const answers = async (url: string) => (url === '/api/commercial/csrf' ? { token: 'csrf-token' } : { status: 'received' })
const refuses = (statusCode: number, code: string) => async (url: string) => {
  if (url === '/api/commercial/csrf') return { token: 'csrf-token' }
  throw { statusCode, data: { statusCode, data: { code } } }
}

describe('/demo/quote', () => {
  it('sends trimmed company and activity with only the server-owned registered contact', async () => {
    const view = open(answers)
    expect(view.node('textarea')).toBeUndefined()
    expect(view.field('contact-name')).toBeUndefined()
    await view.fill('company', '  Example  ')
    await view.fill('activity', '  Retail  ')
    await view.send()
    expect(view.$fetch.mock.calls).toEqual([
      ['/api/commercial/csrf'],
      ['/api/commercial/demo/quote', { method: 'POST', body: { company: 'Example', activity: 'Retail', contact: 'registered' }, headers: { 'x-liwan-csrf': 'csrf-token' }, retry: 0 }],
    ])
    expect(view.alert()).toBe('demo.quote.received')
    expect(view.node('form')).toBeUndefined()
  })

  it('explains that a repeat submission keeps the original accepted details', async () => {
    const view = open(async url => url === '/api/commercial/csrf' ? { token: 'csrf-token' } : { status: 'already_received' })
    await view.fill('company', 'New company')
    await view.fill('activity', 'New activity')
    await view.send()
    expect(view.alert()).toBe('demo.quote.alreadyReceived')
    expect(findText(view.root, 'demo.quote.alreadyReceivedHint')).toBeDefined()
    expect(view.node('form')).toBeUndefined()
  })

  it('normalizes an alternate mobile and omits alternate fields after switching back', async () => {
    const view = open(answers)
    await view.fill('company', 'Example')
    await view.fill('activity', 'Retail')
    await view.contact('alternate')
    await view.fill('contact-name', '  Amal  ')
    await view.fill('contact-mobile', '٠٥٠ ٠٠٠ ٠٠٠١')
    await view.send()
    expect(view.$fetch.mock.calls[1]?.[1]).toMatchObject({ body: { company: 'Example', activity: 'Retail', contact: 'alternate', contact_name: 'Amal', contact_mobile: '+966500000001' } })
    const second = open(answers)
    await second.fill('company', 'Example')
    await second.fill('activity', 'Retail')
    await second.contact('alternate')
    await second.fill('contact-name', 'Amal')
    await second.fill('contact-mobile', '+201001234567')
    await second.contact('registered')
    expect(second.field('contact-mobile')).toBeUndefined()
    await second.send()
    expect(second.$fetch.mock.calls[1]?.[1]).toMatchObject({ body: { company: 'Example', activity: 'Retail', contact: 'registered' } })
  })

  it.each(['', 'x'.repeat(121), 'two\nlines'])('refuses invalid required names before CSRF (%s)', async company => {
    const view = open(answers)
    await view.fill('company', company)
    await view.fill('activity', 'Retail')
    await view.send()
    expect(view.$fetch).not.toHaveBeenCalled()
    expect(view.alert()).toBe('demo.quote.invalid')
  })

  it.each([
    ['activity', ''], ['activity', 'a'.repeat(121)], ['activity', 'two\nlines'],
    ['contact-name', ''], ['contact-name', 'a'.repeat(121)], ['contact-name', 'two\nlines'],
  ])('refuses invalid %s before sending any personal data', async (field, value) => {
    const view = open(answers)
    await view.fill('company', 'Example')
    await view.fill('activity', 'Retail')
    await view.contact('alternate')
    await view.fill('contact-name', 'Amal')
    await view.fill('contact-mobile', '+201001234567')
    await view.fill(field, value)
    await view.send()
    expect(view.$fetch).not.toHaveBeenCalled()
    expect(view.alert()).toBe('demo.quote.invalid')
  })

  it('accepts an international alternate mobile without changing its country', async () => {
    const view = open(answers)
    await view.fill('company', 'Example')
    await view.fill('activity', 'Retail')
    await view.contact('alternate')
    await view.fill('contact-name', 'Amal')
    await view.fill('contact-mobile', '+٢٠ ١٠٠١٢٣٤٥٦٧')
    await view.send()
    expect(view.$fetch.mock.calls[1]?.[1]).toMatchObject({ body: { contact_mobile: '+201001234567' } })
  })

  it('refuses malformed alternate details and forgets personal draft on remount', async () => {
    const view = open(answers)
    await view.fill('company', 'Example')
    await view.fill('activity', 'Retail')
    await view.contact('alternate')
    await view.fill('contact-name', 'Amal')
    await view.fill('contact-mobile', '123')
    await view.send()
    expect(view.$fetch).not.toHaveBeenCalled()
    const refreshed = open(answers)
    expect(refreshed.field('company')?.props.value).toBe('')
    expect(refreshed.field('contact-name')).toBeUndefined()
  })

  it('shows vendor support why it cannot request a call', () => {
    const view = open(answers, true, true)
    expect(view.alert()).toBe('demo.quote.support.title')
    expect(findText(view.root, 'demo.quote.support.description')).toBeDefined()
    for (const absent of ['form', 'textarea', 'button']) expect(view.node(absent)).toBeUndefined()
  })

  it('guards repeated clicks while a request is pending and after it succeeds', async () => {
    let complete!: (value: unknown) => void
    const view = open(async url => url === '/api/commercial/csrf'
      ? { token: 'csrf-token' }
      : new Promise(done => { complete = done }))
    await view.fill('company', 'Example')
    await view.fill('activity', 'Retail')
    const submit = view.node('form')!.props.onSubmit as (event: unknown) => void
    const click = () => submit({ preventDefault() {} })
    click()
    click()
    await settle()
    expect(view.node('button')!.props.disabled).toBe(true)
    expect(view.node('button')!.props.loading).toBe(true)
    expect(view.$fetch).toHaveBeenCalledTimes(2)
    complete({ status: 'received' })
    await settle()
    click()
    await settle()
    expect(view.$fetch).toHaveBeenCalledTimes(2)
    expect(view.alert()).toBe('demo.quote.received')
  })

  it('sends nothing before the page has hydrated', async () => {
    const view = open(answers, false)
    expect(view.node('button')!.props.disabled).toBe(true)
    await view.send()
    expect(view.$fetch).not.toHaveBeenCalled()
    view.hydration.value = true
    await Vue.nextTick()
    expect(view.node('button')!.props.disabled).toBe(false)
    await view.fill('company', 'Example')
    await view.fill('activity', 'Retail')
    await view.send()
    expect(view.$fetch).toHaveBeenCalledTimes(2)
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
  ])('explains a %s %s and allows retry', async (statusCode, code, message) => {
    const view = open(refuses(statusCode, code))
    await view.fill('company', 'Example')
    await view.fill('activity', 'Retail')
    await view.send()
    expect(view.alert()).toBe(message)
    expect(view.node('button')!.props.disabled).toBe(false)
    await view.send()
    expect(view.$fetch).toHaveBeenCalledTimes(4)
  })

  it('reports an expired demo like any other, shows no local error and lets the redirect leave', async () => {
    const ended = vi.fn()
    tenantSuspension.onSessionEnd(ended)
    const view = open(refuses(403, 'demo_expired'))
    await view.fill('company', 'Example')
    await view.fill('activity', 'Retail')
    await view.send()
    expect(ended).toHaveBeenCalledWith('demo_expired')
    expect(view.alert()).toBeUndefined()
    expect(view.node('unsaved')).toBeUndefined()
  })
})
