import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import ts from 'typescript'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '../../../../../../packages/ui/test/helpers/renderShared'
import { errorKey, errorStatus } from '../loginFlow'

const transpile = (s: string) => ts.transpileModule(s, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
const stripImports = (s: string) => s.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')

const inputStub = Vue.defineComponent({
  inheritAttrs: false,
  props: { id: String, type: String, modelValue: String, disabled: Boolean, autocomplete: String, ui: Object },
  setup(props, { attrs, slots }) {
    return () => Vue.h('div', { class: 'u-input-stub' }, [
      Vue.h('input', { ...attrs, class: props.ui?.base, id: props.id, type: props.type, value: props.modelValue, disabled: props.disabled, autocomplete: props.autocomplete }),
      slots.leading ? Vue.h('span', { 'data-slot': 'leading' }, slots.leading()) : null,
      slots.trailing ? Vue.h('span', { 'data-slot': 'trailing' }, slots.trailing()) : null,
    ])
  },
})

const buttonStub = Vue.defineComponent({
  inheritAttrs: false,
  props: { icon: String, disabled: Boolean, label: String },
  setup(props, { attrs, slots }) {
    return () => Vue.h('button', { ...attrs, 'data-icon': props.icon, disabled: props.disabled }, slots.default?.() ?? props.label)
  },
})

afterEach(() => { vi.unstubAllGlobals() })

describe('AuthPasswordInput', () => {
  it.each([
    ['rtl', 'text-end', 'leading'],
    ['ltr', 'text-start', 'trailing'],
  ])('aligns credentials to the locale start and reserves the eye slot (%s)', async (dir, alignment, slot) => {
    const html = await renderShared(resolve(import.meta.dirname, '../PasswordInput.vue'), {
      modelValue: 'Mixed!password123', placeholder: dir === 'rtl' ? 'كلمة المرور' : 'Password',
    }, {}, {
      stubs: { ...DEFAULT_STUBS, UInput: inputStub, UButton: buttonStub },
      globals: { useI18n: () => ({ t: (key: string) => key, localeProperties: Vue.ref({ dir }) }) },
    })
    expect(html).toMatch(new RegExp(`<input[^>]*class="${alignment} pointer-coarse:${dir === 'rtl' ? 'ps' : 'pe'}-14"`))
    expect(html).toMatch(/<input[^>]*dir="ltr"/)
    expect(html).toContain('value="Mixed!password123"')
    expect(html).toContain(`data-slot="${slot}"`)
    expect(html).not.toContain(`data-slot="${slot === 'leading' ? 'trailing' : 'leading'}"`)
  })

  it('renders an LTR password input with an accessible eye toggle button', async () => {
    const html = await renderShared(resolve(import.meta.dirname, '../PasswordInput.vue'), {
      id: 'password',
      modelValue: 'secret',
      autocomplete: 'new-password',
    }, {}, {
      stubs: { ...DEFAULT_STUBS, UInput: inputStub, UButton: buttonStub },
      messages: { 'auth.showPassword': 'إظهار كلمة المرور', 'auth.hidePassword': 'إخفاء كلمة المرور' },
    })
    expect(html).toContain('dir="ltr"')
    expect(html).toContain('id="password"')
    expect(html).toContain('type="password"')
    expect(html).toContain('autocomplete="new-password"')
    expect(html).toContain('data-icon="i-lucide-eye"')
    expect(html).toContain('<span class="sr-only">إظهار كلمة المرور</span>')
    expect(html).not.toContain('aria-label="إظهار كلمة المرور"')
    expect(html).toContain('aria-pressed="false"')
    expect(html).toContain('pointer-coarse:min-h-11 pointer-coarse:min-w-11')
  })
})

describe('AuthLocaleToggle', () => {
  it('renders the other locale label with its lang attribute and hydration guard', async () => {
    const choose = vi.fn()
    const html = await renderShared(resolve(import.meta.dirname, '../LocaleToggle.vue'), {}, {}, {
      hydrated: false,
      modules: { '@/composables/useLocaleChoice': { useLocaleChoice: () => ({ other: Vue.ref({ code: 'en', name: 'English' }), choose }) } },
      stubs: { ...DEFAULT_STUBS, UButton: buttonStub },
    })
    expect(html).toContain('data-testid="locale-toggle"')
    expect(html).toContain('lang="en"')
    expect(html).toContain('English')
    expect(html).toMatch(/<button[^>]*disabled/)
  })
})

describe('TurnstileWidget', () => {
  it('renders with size flexible and exposes retry() that re-renders after failure', async () => {
    const filename = resolve(import.meta.dirname, '../TurnstileWidget.vue')
    const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
    const script = stripImports(compileScript(descriptor, { id: 'turnstile-test' }).content).replace('export default', 'return')
    const render = vi.fn(() => 'widget-1')
    const reset = vi.fn()
    const remove = vi.fn()
    vi.stubGlobal('turnstile', { render, reset, remove })

    let exposed: { reset?: () => void; retry?: () => Promise<void> } = {}
    const mounted: Array<() => unknown> = []
    const bindings = {
      _defineComponent: Vue.defineComponent,
      ref: Vue.ref,
      watch: Vue.watch,
      onMounted: (fn: () => unknown) => mounted.push(fn),
      onBeforeUnmount: () => {},
    }
    const comp = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings))
    const emit = vi.fn()
    const state = comp.setup(
      { siteKey: 'pk', scriptUrl: 'https://widget.example.test/api.js', language: 'ar', label: 'Security check' },
      { expose: (api: typeof exposed) => { exposed = api }, emit },
    )
    state.host.value = {} as HTMLElement
    await mounted[0]!()
    expect(render).toHaveBeenCalledWith(state.host.value, expect.objectContaining({ size: 'flexible', sitekey: 'pk', language: 'ar' }))

    await exposed.retry!()
    expect(remove).toHaveBeenCalledWith('widget-1')
    expect(emit).toHaveBeenCalledWith('cleared')
    expect(render).toHaveBeenCalledTimes(2)
  })
})

describe('loginFlow transport error mapping', () => {
  it('maps rate_limited and unavailable codes and reads HTTP status codes', () => {
    expect(errorKey('rate_limited')).toBe('auth.rateLimited')
    expect(errorKey('unavailable')).toBe('auth.serviceUnavailable')
    expect(errorKey('tenant_upstream_unavailable')).toBe('auth.serviceUnavailable')
    expect(errorStatus({ statusCode: 429 })).toBe(429)
    expect(errorStatus({ status: 503 })).toBe(503)
    expect(errorStatus({ response: { status: 502 } })).toBe(502)
    expect(errorStatus(new Error('network'))).toBe(0)
  })
})
