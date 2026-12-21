import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import * as Vue from 'vue'
import ts from 'typescript'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as contracts from '@liwan/contracts'
import { ForgotPasswordInputSchema, MIN_PASSWORD_LENGTH, MobileSchema } from '@liwan/contracts'
import { DEFAULT_STUBS, renderShared } from '../../../../../packages/ui/test/helpers/renderShared'
import * as loginFlow from '../../components/auth/loginFlow'
import { errorSeconds, normalizeCode } from '../../components/auth/loginFlow'
import * as workspaceHost from '../../components/auth/workspaceHost'
import * as accountPublic from '../../composables/useAccountPublic'
import { accountLinkFailure } from '../../composables/useAccountPublic'
import * as apiModule from '../../composables/useApi'
import { ApiError } from '../../composables/useApi'
import * as meModule from '../../composables/useMe'
import { normalizeMobileInput } from '../../composables/useMe'
import * as accessPolicy from '../../utils/accessPolicy'
import { postLoginPath } from '../../utils/accessPolicy'
import * as workspaceSlug from '../../utils/workspaceSlug'

const transpile = (s: string) => ts.transpileModule(s, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
const stripImports = (s: string) => s.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')

function compilePage(relPath: string, id: string, bindings: Record<string, unknown>) {
  const filename = resolve(import.meta.dirname, relPath)
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const script = stripImports(compileScript(descriptor, { id }).content).replace('export default', 'return')
  return new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings)).setup({}, { expose: () => {} })
}

const passthrough = (tag: string) => Vue.defineComponent({
  inheritAttrs: false,
  setup(_, { attrs, slots }) { return () => Vue.h(tag, attrs, slots.default?.()) },
})

const pageStubs: Record<string, Vue.Component> = {
  ...DEFAULT_STUBS,
  SharedStandalonePage: Vue.defineComponent({
    inheritAttrs: false,
    setup(_, { slots }) { return () => Vue.h('main', [slots.brand?.(), slots.header?.(), slots.default?.(), slots.footer?.()]) },
  }),
  SharedBrandWordmark: passthrough('span'),
  SharedSaduDivider: passthrough('hr'),
  SharedSaduLoader: passthrough('span'),
  SharedSubCard: passthrough('div'),
  SharedInlineConfirm: passthrough('div'),
  AuthLocaleToggle: passthrough('button'),
  AuthTurnstileWidget: passthrough('div'),
  UForm: passthrough('form'),
  UFormField: passthrough('div'),
  UCheckbox: Vue.defineComponent({
    inheritAttrs: false,
    props: { disabled: Boolean },
    setup(props, { attrs }) { return () => Vue.h('input', { ...attrs, type: 'checkbox', disabled: props.disabled }) },
  }),
  UInput: Vue.defineComponent({
    inheritAttrs: false,
    props: { disabled: Boolean },
    setup(props, { attrs }) { return () => Vue.h('input', { ...attrs, disabled: props.disabled }) },
  }),
  AuthPasswordInput: Vue.defineComponent({
    inheritAttrs: false,
    props: { id: String, disabled: Boolean },
    setup(props, { attrs }) { return () => Vue.h('input', { ...attrs, id: props.id, type: 'password', disabled: props.disabled }) },
  }),
  UButton: Vue.defineComponent({
    inheritAttrs: false,
    props: { label: String, disabled: Boolean, type: String },
    setup(props, { attrs }) { return () => Vue.h('button', { ...attrs, type: props.type, disabled: props.disabled }, props.label) },
  }),
  'i18n-t': passthrough('span'),
}

const sharedModules: Record<string, unknown> = {
  '@liwan/contracts': contracts,
  '@/components/auth/loginFlow': loginFlow,
  '@/components/auth/workspaceHost': workspaceHost,
  '@/components/auth/useResendWait': { useResendWait: () => ({ seconds: Vue.ref(0), waiting: Vue.ref(false), start: () => {}, stop: () => {} }) },
  '@/composables/useAccountPublic': { ...accountPublic, useAccountPublic: () => ({ checkToken: () => Promise.resolve(true), acceptInvitation: vi.fn(), requestPasswordReset: vi.fn(), resetPassword: vi.fn() }) },
  '@/composables/useApi': apiModule,
  '@/composables/useMe': { ...meModule, useRequestMobileCode: () => vi.fn(), useVerifyMobileCode: () => vi.fn() },
  '@/composables/useSignOut': { useSignOut: () => vi.fn() },
  '@/utils/workspaceSlug': workspaceSlug,
  '~/utils/accessPolicy': accessPolicy,
}

function makeStorage(initial: Record<string, string> = {}) {
  const map = new Map<string, string>(Object.entries(initial))
  return {
    getItem: vi.fn((key: string) => map.get(key) ?? null),
    setItem: vi.fn((key: string, value: string) => { map.set(key, value) }),
    removeItem: vi.fn((key: string) => { map.delete(key) }),
  }
}

afterEach(() => { vi.unstubAllGlobals() })

describe('invite/accept SSR and reload-safe token handling', () => {
  it('starts in checking on SSR, recovers token from hash/sessionStorage, strips hash, and clears storage on success', async () => {
    const storage = makeStorage()
    const replaceState = vi.fn()
    vi.stubGlobal('sessionStorage', storage)
    vi.stubGlobal('history', { replaceState })
    vi.stubGlobal('window', { location: { hash: '#token=tok-123', pathname: '/invite/accept', search: '' } })

    const mounted: Array<() => Promise<void>> = []
    const fetch = vi.fn((url: string) => url.endsWith('/check') ? Promise.resolve({ usable: true }) : Promise.resolve({ login: 'owner@acme.sa' }))
    const state = compilePage('../invite/accept.vue', 'invite-accept-ux', {
      MIN_PASSWORD_LENGTH,
      _defineComponent: Vue.defineComponent, computed: Vue.computed, ref: Vue.ref,
      onMounted: (fn: () => Promise<void>) => mounted.push(fn),
      definePageMeta: () => {}, useHead: () => {}, useHydrated: () => Vue.ref(true),
      useI18n: () => ({ t: (key: string) => key }),
      useBranding: () => ({ branding: Vue.ref(null) }),
      $fetch: fetch,
    })

    expect(state.state.value).toBe('checking')
    await mounted[0]!()
    expect(storage.setItem).toHaveBeenCalledWith('liwan:invite:token', 'tok-123')
    expect(replaceState).toHaveBeenCalledWith(null, '', '/invite/accept')
    expect(state.state.value).toBe('form')

    // Defers errors until submit attempt.
    expect(state.passwordError.value).toBeUndefined()
    await state.submit()
    expect(state.passwordError.value).toBe('invite.ruleLength')
    expect(fetch).toHaveBeenCalledTimes(1)

    state.password.value = 'A-long-enough-secret-1'
    state.confirm.value = 'A-long-enough-secret-1'
    await state.submit()
    expect(state.state.value).toBe('success')
    expect(state.login.value).toBe('owner@acme.sa')
    expect(storage.removeItem).toHaveBeenCalledWith('liwan:invite:token')

    // Reload after hash was stripped still finds the token in sessionStorage.
    storage.setItem('liwan:invite:token', 'tok-reload')
    vi.stubGlobal('window', { location: { hash: '', pathname: '/invite/accept', search: '' } })
    const mountedReload: Array<() => Promise<void>> = []
    const reloaded = compilePage('../invite/accept.vue', 'invite-accept-reload', {
      MIN_PASSWORD_LENGTH,
      _defineComponent: Vue.defineComponent, computed: Vue.computed, ref: Vue.ref,
      onMounted: (fn: () => Promise<void>) => mountedReload.push(fn),
      definePageMeta: () => {}, useHead: () => {}, useHydrated: () => Vue.ref(true),
      useI18n: () => ({ t: (key: string) => key }),
      useBranding: () => ({ branding: Vue.ref(null) }),
      $fetch: fetch,
    })
    await mountedReload[0]!()
    expect(reloaded.token.value).toBe('tok-reload')
    expect(reloaded.state.value).toBe('form')
  })
})

describe('forgot-password UX behaviors', () => {
  it('defers email validation until blur/submit, maps 429 to rateLimited, and supports resend + tryAnother', async () => {
    const start = vi.fn()
    const stop = vi.fn()
    const requestPasswordReset = vi.fn()
      .mockRejectedValueOnce(new ApiError(429, 'rate_limited', 'too many'))
      .mockResolvedValue(undefined)
    const state = compilePage('../forgot-password.vue', 'forgot-ux', {
      ForgotPasswordInputSchema, accountLinkFailure, ApiError,
      _defineComponent: Vue.defineComponent, computed: Vue.computed, ref: Vue.ref,
      definePageMeta: () => {}, useHead: () => {}, useHydrated: () => Vue.ref(true),
      useI18n: () => ({ t: (key: string) => key }),
      useBranding: () => ({ branding: Vue.ref(null) }),
      useAccountPublic: () => ({ requestPasswordReset }),
      useResendWait: () => ({ seconds: Vue.ref(0), waiting: Vue.ref(false), start, stop }),
    })

    state.email.value = 'not-an-email'
    expect(state.emailError.value).toBeUndefined()
    await state.submit()
    expect(state.emailError.value).toBe('accountLink.forgot.emailInvalid')
    expect(requestPasswordReset).not.toHaveBeenCalled()

    state.email.value = 'sara@acme.sa'
    await state.submit()
    expect(state.rateLimited.value).toBe(true)
    expect(state.sent.value).toBe(false)

    await state.submit()
    expect(state.rateLimited.value).toBe(false)
    expect(state.sent.value).toBe(true)
    expect(state.submittedEmail.value).toBe('sara@acme.sa')
    expect(start).toHaveBeenCalledWith(60)

    await state.resend()
    expect(requestPasswordReset).toHaveBeenLastCalledWith({ email: 'sara@acme.sa' })

    state.tryAnother()
    expect(state.sent.value).toBe(false)
    expect(state.email.value).toBe('')
    expect(stop).toHaveBeenCalled()
  })
})

describe('join, reset-password and account/mobile UX behaviors', () => {
  it('strips ?token= into sessionStorage on join and reset-password', async () => {
    for (const [rel, key, purpose] of [
      ['../join.vue', 'liwan:join:token', 'invite'],
      ['../reset-password.vue', 'liwan:reset:token', 'reset'],
    ] as const) {
      const storage = makeStorage()
      const replaceState = vi.fn()
      vi.stubGlobal('sessionStorage', storage)
      vi.stubGlobal('history', { replaceState })
      vi.stubGlobal('window', { location: { href: `https://acme.liwan.example/${purpose}?token=tok-xyz` } })
      const mounted: Array<() => Promise<void>> = []
      const checkToken = vi.fn().mockResolvedValue(true)
      const state = compilePage(rel, `strip-${purpose}`, {
        MIN_PASSWORD_LENGTH, accountLinkFailure,
        _defineComponent: Vue.defineComponent, computed: Vue.computed, ref: Vue.ref,
        onMounted: (fn: () => Promise<void>) => mounted.push(fn),
        definePageMeta: () => {}, useHead: () => {}, useHydrated: () => Vue.ref(true),
        useI18n: () => ({ t: (key: string) => key }),
        useBranding: () => ({ branding: Vue.ref(null) }),
        useRoute: () => ({ query: { token: 'tok-xyz' } }),
        useAccountPublic: () => ({ checkToken, acceptInvitation: vi.fn(), resetPassword: vi.fn() }),
      })
      await mounted[0]!()
      expect(storage.setItem).toHaveBeenCalledWith(key, 'tok-xyz')
      expect(replaceState).toHaveBeenCalledWith(null, '', `/${purpose}`)
      expect(checkToken).toHaveBeenCalledWith('tok-xyz', purpose)
      expect(state.state.value).toBe('form')
    }
  })

  it('defers mobile validation error on account/mobile until blur or submit, accepts spaced pasted codes, and passes plural count to resendIn', async () => {
    const requestCode = vi.fn()
      .mockRejectedValueOnce(new ApiError(429, 'resend_cooldown', 'wait', undefined, { resend_after: 2 }))
      .mockResolvedValue(undefined)
    const verifyCode = vi.fn().mockResolvedValue(undefined)
    const navigateTo = vi.fn()
    const tSpy = vi.fn((key: string, _params?: Record<string, unknown>, count?: number) => (count === undefined ? key : `${key}#${count}`))
    const state = compilePage('../account/mobile.vue', 'mobile-ux', {
      MobileSchema, errorSeconds, normalizeCode, ApiError, normalizeMobileInput, postLoginPath,
      _defineComponent: Vue.defineComponent, computed: Vue.computed, ref: Vue.ref, watch: Vue.watch, onBeforeUnmount: () => {},
      definePageMeta: () => {}, useHead: () => {}, useHydrated: () => Vue.ref(true),
      useI18n: () => ({ t: tSpy }),
      useRoute: () => ({ query: {} }),
      useToast: () => ({ add: vi.fn() }),
      useMe: () => ({ me: Vue.ref({ mobile: null, mobile_required: true }) }),
      useRequestMobileCode: () => requestCode,
      useVerifyMobileCode: () => verifyCode,
      useSignOut: () => vi.fn(),
      navigateTo,
    })

    // Typing "+" does not immediately show an error before blur/submit.
    state.mobile.value = '+'
    expect(state.mobileError.value).toBeNull()

    await state.send()
    expect(state.mobileError.value).toBe('mobileInvalid')
    expect(requestCode).not.toHaveBeenCalled()

    state.mobile.value = '0500000001'
    await state.send()
    expect(state.sendRefusal.value).toBe('cooldown')
    expect(state.sendRefusalText.value).toBe('accountLink.mobileStep.resendIn#2')

    state.resendIn.value = 0
    await state.send()
    expect(requestCode).toHaveBeenCalledWith('+966500000001')
    expect(state.step.value).toBe('code')

    state.code.value = '123 456'
    await state.verify()
    expect(verifyCode).toHaveBeenCalledWith('123456')
  })

  it('renders inputs disabled before hydration and enabled after hydration across standalone auth and onboarding pages', async () => {
    vi.stubGlobal('sessionStorage', makeStorage())
    vi.stubGlobal('history', { replaceState: vi.fn() })
    vi.stubGlobal('window', { location: { href: 'https://acme.liwan.example/join?token=tok-1', hash: '#token=tok-1', pathname: '/invite/accept', search: '' } })

    const baseGlobals = {
      unref: Vue.unref,
      reactive: Vue.reactive,
      definePageMeta: () => {},
      useHead: () => {},
      useBranding: () => ({ branding: Vue.ref(null) }),
      useRequestURL: () => new URL('https://app.liwan.example/find-workspace'),
      useRoute: () => ({ query: { token: 'tok-1' } }),
      useToast: () => ({ add: vi.fn() }),
      useMe: () => ({ me: Vue.ref({ mobile: null, mobile_required: true }) }),
      $fetch: () => Promise.resolve({ usable: true }),
    }

    const pages: Array<{ rel: string; runMount?: boolean; minInputs: number }> = [
      { rel: '../forgot-password.vue', minInputs: 1 },
      { rel: '../find-workspace.vue', minInputs: 2 },
      { rel: '../account/mobile.vue', minInputs: 1 },
      { rel: '../join.vue', runMount: true, minInputs: 2 },
      { rel: '../reset-password.vue', runMount: true, minInputs: 2 },
      { rel: '../invite/accept.vue', runMount: true, minInputs: 2 },
    ]

    for (const { rel, runMount, minInputs } of pages) {
      const globals = runMount ? { ...baseGlobals, onMounted: Vue.onServerPrefetch } : baseGlobals
      const beforeHtml = await renderShared(resolve(import.meta.dirname, rel), {}, {}, { hydrated: false, modules: sharedModules, stubs: pageStubs, globals })
      const beforeInputs = [...beforeHtml.matchAll(/<input\b[^>]*>/g)].map(m => m[0]).filter(tag => !tag.includes('type="checkbox"'))
      expect(beforeInputs.length, `${rel} before hydration`).toBeGreaterThanOrEqual(minInputs)
      for (const tag of beforeInputs) {
        expect(tag, `${rel} must disable before hydration: ${tag}`).toMatch(/\bdisabled\b/)
      }

      const afterHtml = await renderShared(resolve(import.meta.dirname, rel), {}, {}, { hydrated: true, modules: sharedModules, stubs: pageStubs, globals })
      const afterInputs = [...afterHtml.matchAll(/<input\b[^>]*>/g)].map(m => m[0]).filter(tag => !tag.includes('type="checkbox"'))
      expect(afterInputs.length, `${rel} after hydration`).toBeGreaterThanOrEqual(minInputs)
      for (const tag of afterInputs) {
        expect(tag, `${rel} must enable after hydration: ${tag}`).not.toMatch(/\bdisabled\b/)
      }
    }
  })
})
