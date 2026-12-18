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
import { errorCode, errorSeconds, normalizeCode } from '../../components/auth/loginFlow'
import * as workspaceHost from '../../components/auth/workspaceHost'
import { workspaceSuffixFromHost } from '../../components/auth/workspaceHost'
import * as accountPublic from '../../composables/useAccountPublic'
import { accountLinkFailure } from '../../composables/useAccountPublic'
import * as apiModule from '../../composables/useApi'
import { ApiError } from '../../composables/useApi'
import * as meModule from '../../composables/useMe'
import { normalizeMobileInput } from '../../composables/useMe'
import * as accessPolicy from '../../utils/accessPolicy'
import { postLoginPath } from '../../utils/accessPolicy'
import * as subscriptionUtils from '../../utils/subscription'
import { hasAnnualSignupPricing, signupOfferTotals } from '../../utils/subscription'
import * as quickSetupModule from '../../components/auth/quickSetup'
import { displayNameFromEmail, mergeQuickSetupDraft } from '../../components/auth/quickSetup'
import * as workspaceSlug from '../../utils/workspaceSlug'
import { suggestWorkspaceSlug, workspaceSlugShapeOk } from '../../utils/workspaceSlug'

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
  AuthSignupMoney: passthrough('span'),
  AuthSignupProgress: passthrough('div'),
  AuthSignupQuickSetupCard: passthrough('div'),
  AuthSignupTrialSummary: passthrough('section'),
  SharedSegmentedControl: passthrough('div'),
  SharedProgress: passthrough('div'),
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
  '@/components/auth/quickSetup': quickSetupModule,
  '@/components/auth/workspaceHost': workspaceHost,
  '@liwan/ui/app/utils/formatDate': { formatDateTime: (iso: string) => iso },
  '@/components/auth/useResendWait': { useResendWait: () => ({ seconds: Vue.ref(0), waiting: Vue.ref(false), start: () => {}, stop: () => {} }) },
  '@/composables/useAccountPublic': { ...accountPublic, useAccountPublic: () => ({ checkToken: () => Promise.resolve(true), acceptInvitation: vi.fn(), requestPasswordReset: vi.fn(), resetPassword: vi.fn() }) },
  '@/composables/useApi': apiModule,
  '@/composables/useMe': { ...meModule, useRequestMobileCode: () => vi.fn(), useVerifyMobileCode: () => vi.fn() },
  '@/composables/useSignOut': { useSignOut: () => vi.fn() },
  '@/utils/subscription': subscriptionUtils,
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

describe('register UX enhancements', () => {
  function mountRegister(fetch: ReturnType<typeof vi.fn>) {
    return compilePage('../register.vue', 'register-ux', {
      errorCode, errorSeconds, hasAnnualSignupPricing, normalizeCode, normalizeMobileInput, signupOfferTotals, suggestWorkspaceSlug, workspaceSlugShapeOk, workspaceSuffixFromHost,
      ForgotPasswordInputSchema: { safeParse: () => ({ success: true }) },
      _defineComponent: Vue.defineComponent, computed: Vue.computed, onMounted: () => {}, onBeforeUnmount: () => {},
      reactive: Vue.reactive, ref: Vue.ref, watch: Vue.watch, $fetch: fetch,
      definePageMeta: () => {}, useHead: () => {}, useHydrated: () => Vue.ref(true),
      useRequestURL: () => new URL('https://app.staging.liwan.test/register'),
      useI18n: () => ({ t: (key: string) => key, te: () => true, locale: Vue.ref('ar') }),
      useResendWait: () => ({ seconds: Vue.ref(0), waiting: Vue.ref(false), start: () => {}, stop: () => {} }),
    })
  }

  it('defers invalid slug error until blur while showing unavailable live, and formats Western 0-9 digits', async () => {
    const state = mountRegister(vi.fn())
    expect(state.workspaceSuffix.value).toBe('.staging.liwan.test')
    state.editSlug('a')
    await Vue.nextTick()
    expect(state.slugState.value).toBe('invalid')
    expect(state.slugError.value).toBeUndefined()
    state.slugTouched.value = true
    expect(state.slugError.value).toBe('signup.errors.slugInvalid')

    state.slugState.value = 'unavailable'
    state.slugTouched.value = false
    expect(state.slugError.value).toBe('signup.slug.unavailable')

    // Western 0-9 digits even when locale is Arabic.
    expect(state.quantity.value.format(14)).toBe('14')
    expect(state.formatMoney(9900)).toMatch(/99\.00/)
  })

  it('does not pre-disable submit on invalid slug and reveals the inline slug error on submit', async () => {
    const fetch = vi.fn()
    const filename = resolve(import.meta.dirname, '../register.vue')
    const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
    const compiled = compileScript(descriptor, { id: 'register-invalid-slug' })
    const templateCode = compileTemplate({
      source: descriptor.template!.content,
      filename,
      id: 'register-invalid-slug',
      compilerOptions: { bindingMetadata: compiled.bindings },
    }).code
    const templateJs = ts.transpileModule(templateCode, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS } }).outputText
    const tplExports: { render?: Vue.RenderFunction } = {}
    new Function('require', 'exports', templateJs)(() => Vue, tplExports)

    const state = mountRegister(fetch)
    state.offer.value = {
      offer_revision: 'rev-1',
      currency: 'SAR',
      currency_exponent: 2,
      trial_days: 14,
      base_monthly_minor: 0,
      included_users: 5,
      included_storage_mb: 5120,
      included_extra_branches: 0,
      included_apps: [],
      apps: [],
      tax: { kind: 'none' },
    }
    state.legal.value = {
      legal_base_url: 'https://legal.liwan.example',
      terms_version: 'v1',
      human_check: { site_key: 'site-key', script_url: 'https://widget.liwan.example/api.js' },
    }
    state.humanToken.value = 'tok-human'
    state.details.company_name = 'شركة المثال'
    state.details.admin_name = 'سارة'
    state.details.email = 'sara@acme.example'
    state.details.mobile = '0500000001'
    state.details.accept_terms = true

    const renderCurrent = () => {
      const app = Vue.createSSRApp(Vue.defineComponent({ setup: () => state, render: tplExports.render }))
      for (const [tag, comp] of Object.entries(pageStubs)) app.component(tag, comp)
      return renderToString(app)
    }

    // Typing a short invalid slug without blurring keeps Submit enabled and hides the error until submit.
    state.editSlug('a')
    await Vue.nextTick()
    expect(state.slugState.value).toBe('invalid')
    expect(state.slugError.value).toBeUndefined()
    const invalidSlugHtml = await renderCurrent()
    const submitBtn = invalidSlugHtml.match(/<button[^>]*type="submit"[^>]*>/)?.[0] ?? ''
    expect(submitBtn).toBeTruthy()
    expect(submitBtn).not.toMatch(/\bdisabled\b/)
    expect(state.validateDetails(state.details)).toEqual([{ name: 'slug', message: 'signup.errors.slugInvalid' }])

    // Submitting sets slugTouched, reveals the inline slug error, and does not send a network request.
    await state.submitDetails()
    expect(state.slugTouched.value).toBe(true)
    expect(state.slugError.value).toBe('signup.errors.slugInvalid')
    expect(fetch).not.toHaveBeenCalled()

    // Contrast: an unavailable slug still disables Submit in the rendered output.
    state.slugState.value = 'unavailable'
    const unavailableHtml = await renderCurrent()
    expect(unavailableHtml.match(/<button[^>]*type="submit"[^>]*>/)?.[0]).toMatch(/\bdisabled\b/)
  })

  it('auto-completes once both channels are verified and guards Edit details behind confirmation', async () => {
    const fetch = vi.fn().mockResolvedValue({ ok: true })
    const state = mountRegister(fetch)
    state.signupId.value = 'signup-1'
    state.step.value = 'verify'
    state.details.slug = 'acme'

    // Before verifying anything, editing details goes straight back without confirmation.
    state.requestEditDetails()
    expect(state.confirmingEditDetails.value).toBe(false)
    expect(state.step.value).toBe('details')

    // After verifying one channel, editing details asks for confirmation first.
    state.signupId.value = 'signup-1'
    state.step.value = 'verify'
    state.codes.sms = '123 456'
    await state.verifyCode('sms')
    expect(state.verified.sms).toBe(true)
    expect(state.step.value).toBe('verify')
    state.requestEditDetails()
    expect(state.confirmingEditDetails.value).toBe(true)

    // Verifying the second channel auto-completes into preparing.
    state.codes.email = '654 321'
    await state.verifyCode('email')
    expect(state.verified.email).toBe(true)
    expect(state.step.value).toBe('preparing')
    expect(fetch).toHaveBeenCalledWith('/api/commercial/signup/complete', { method: 'POST', body: { signup_id: 'signup-1', slug: 'acme' } })
  })

  it('lets a delayed preparing screen check status immediately', async () => {
    const fetch = vi.fn().mockResolvedValue({ state: 'preparing' })
    const state = mountRegister(fetch)
    state.step.value = 'preparing'
    state.preparing.value = 'delayed'
    await state.checkStatusNow()
    expect(fetch).toHaveBeenCalledWith('/api/commercial/signup/status', { method: 'POST', body: {} })
    expect(state.preparing.value).toBe('preparing')
  })
})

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
      formatDateTime: (iso: string) => iso,
      displayNameFromEmail,
      mergeQuickSetupDraft,
      _defineComponent: Vue.defineComponent, computed: Vue.computed, ref: Vue.ref,
      onMounted: (fn: () => Promise<void>) => mounted.push(fn),
      onBeforeUnmount: () => {},
      definePageMeta: () => {}, useHead: () => {}, useHydrated: () => Vue.ref(true),
      useI18n: () => ({ t: (key: string) => key }),
      useBranding: () => ({ branding: Vue.ref(null) }),
      useRequestURL: () => new URL('https://acme.liwan.example/invite/accept'),
      useRouter: () => ({ replace: vi.fn() }),
      useMe: () => ({ me: Vue.ref(null), refresh: vi.fn(async () => {}) }),
      useCustomerCapabilities: () => ({ can: () => true }),
      useSubscriptionApi: () => ({ activateTrial: vi.fn(), trialActivation: vi.fn() }),
      useTrialActivationChecked: () => Vue.ref(null),
      useApi: () => ({ $api: vi.fn() }),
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
      formatDateTime: (iso: string) => iso,
      displayNameFromEmail,
      mergeQuickSetupDraft,
      _defineComponent: Vue.defineComponent, computed: Vue.computed, ref: Vue.ref,
      onMounted: (fn: () => Promise<void>) => mountedReload.push(fn),
      onBeforeUnmount: () => {},
      definePageMeta: () => {}, useHead: () => {}, useHydrated: () => Vue.ref(true),
      useI18n: () => ({ t: (key: string) => key }),
      useBranding: () => ({ branding: Vue.ref(null) }),
      useRequestURL: () => new URL('https://acme.liwan.example/invite/accept'),
      useRouter: () => ({ replace: vi.fn() }),
      useMe: () => ({ me: Vue.ref(null), refresh: vi.fn(async () => {}) }),
      useCustomerCapabilities: () => ({ can: () => true }),
      useSubscriptionApi: () => ({ activateTrial: vi.fn(), trialActivation: vi.fn() }),
      useTrialActivationChecked: () => Vue.ref(null),
      useApi: () => ({ $api: vi.fn() }),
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
      useRouter: () => ({ replace: vi.fn() }),
      useRoute: () => ({ query: { token: 'tok-1' } }),
      useToast: () => ({ add: vi.fn() }),
      useMe: () => ({ me: Vue.ref({ mobile: null, mobile_required: true }), refresh: vi.fn(async () => {}) }),
      useCustomerCapabilities: () => ({ can: () => true }),
      useSubscriptionApi: () => ({ activateTrial: vi.fn(), trialActivation: vi.fn() }),
      useTrialActivationChecked: () => Vue.ref(null),
      useApi: () => ({ $api: vi.fn() }),
      $fetch: () => Promise.resolve({ usable: true }),
    }

    const pages: Array<{ rel: string; runMount?: boolean; minInputs: number }> = [
      { rel: '../forgot-password.vue', minInputs: 1 },
      { rel: '../find-workspace.vue', minInputs: 2 },
      { rel: '../register.vue', minInputs: 5 },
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
