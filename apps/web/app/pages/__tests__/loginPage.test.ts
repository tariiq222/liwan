import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import * as Vue from 'vue'
import ts from 'typescript'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { LoginChannelsSchema, LoginStepSchema, LoginVerifyResultSchema } from '@liwan/contracts'
import { errorCode, errorKey, errorSeconds, errorStatus, offeredChannels, preferredChannel } from '../../components/auth/loginFlow'
import { findWorkspaceUrlFromOrigin } from '../../components/auth/workspaceHost'
import { postLoginPath } from '../../utils/accessPolicy'
import { DEMO_EXPIRED, sessionEndReason } from '../../utils/tenantSuspension'

const transpile = (s: string) => ts.transpileModule(s, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
const stripImports = (s: string) => s.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
const filename = resolve(import.meta.dirname, '../login.vue')
const source = readFileSync(filename, 'utf8')
const originalTenancyMode = process.env.LIWAN_TENANCY_MODE

afterEach(() => {
  if (originalTenancyMode === undefined) delete process.env.LIWAN_TENANCY_MODE
  else process.env.LIWAN_TENANCY_MODE = originalTenancyMode
})

interface MountLoginOptions {
  direction?: 'rtl' | 'ltr'
  hydrated?: boolean
  branding?: { name: string; logo_url: string | null } | null
  isServer?: boolean
  tenancyMode?: string
  customerCommercialEnabled?: boolean | string
  customerCommercialPublicOrigin?: string
  reason?: string
  demoHost?: boolean
  demoSiteUrl?: string | null
  next?: string
}

const compiledLogin = (inlineTemplate: boolean) => compileScript(parse(source, { filename }).descriptor, { id: 'login-page', inlineTemplate })
  .content.replace(/\bimport\.meta\.server\b/g, '__isServer')

/** Everything the page imports or auto-imports, and the spies a test reads. */
function loginBindings(fetch: ReturnType<typeof vi.fn>, options: MountLoginOptions) {
  if (options.tenancyMode === undefined) delete process.env.LIWAN_TENANCY_MODE
  else process.env.LIWAN_TENANCY_MODE = options.tenancyMode
  const navigateTo = vi.fn()
  const refresh = vi.fn().mockResolvedValue(undefined)
  const reportSessionEnd = vi.fn()
  let headFactory: (() => { title: string }) | undefined
  const bindings = {
    __isServer: options.isServer ?? true,
    LoginChannelsSchema, LoginStepSchema, LoginVerifyResultSchema,
    LoginCodeStep: {},
    errorCode, errorKey, errorSeconds, errorStatus, offeredChannels, preferredChannel, findWorkspaceUrlFromOrigin, postLoginPath,
    DEMO_EXPIRED, sessionEndReason, reportSessionEnd,
    useDemoHost: () => Vue.ref(options.demoHost ?? false),
    useDemoSiteUrls: () => Vue.ref({ siteUrl: options.demoSiteUrl ?? null, expiredUrl: null }),
    _defineComponent: Vue.defineComponent, computed: Vue.computed, reactive: Vue.reactive, ref: Vue.ref,
    onBeforeMount: () => {}, onMounted: () => {},
    definePageMeta: () => {},
    useHead: (fn: () => { title: string }) => { headFactory = fn },
    useHydrated: () => Vue.ref(options.hydrated ?? true),
    useI18n: () => ({ t: (key: string) => key, localeProperties: Vue.ref({ dir: options.direction ?? 'rtl' }) }),
    useBranding: () => ({ branding: Vue.ref(options.branding ?? null) }),
    useRoute: () => ({ query: { ...(options.reason ? { reason: options.reason } : {}), ...(options.next ? { next: options.next } : {}) } }),
    useRequestURL: () => new URL('https://acme.liwan.example/login'),
    useState: <T>(_key: string, init: () => T) => Vue.ref(init()),
    useRuntimeConfig: () => ({
      customerCommercialEnabled: options.customerCommercialEnabled ?? false,
      customerCommercialPublicOrigin: options.customerCommercialPublicOrigin ?? '',
    }),
    useMe: () => ({ me: Vue.ref(null), refresh, customerCommercialEnabled: options.customerCommercialEnabled === true || options.customerCommercialEnabled === 'true' }),
    navigateTo,
    $fetch: fetch,
  }
  return { bindings, navigateTo, reportSessionEnd, headTitle: () => headFactory?.().title }
}

function mountLogin(fetch: ReturnType<typeof vi.fn>, options: MountLoginOptions = {}) {
  const { bindings, ...spies } = loginBindings(fetch, options)
  const script = stripImports(compiledLogin(false)).replace('export default', 'return')
  const state = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings)).setup({}, { expose: () => {} })
  state.state.login = 'sara@acme.sa'
  state.state.password = 'secret-password'
  return { state, ...spies }
}

/** The password step as the server renders it. */
function renderLogin(options: MountLoginOptions) {
  const { bindings } = loginBindings(vi.fn(), options)
  const code = ts.transpileModule(compiledLogin(true), { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, esModuleInterop: true } }).outputText
  const exports: { default?: Vue.Component } = {}
  const require = (specifier: string) => (specifier === 'vue' ? Vue : { __esModule: true, default: {}, ...bindings })
  new Function('require', 'exports', ...Object.keys(bindings), code)(require, exports, ...Object.values(bindings))
  const app = Vue.createSSRApp(exports.default!)
  app.config.globalProperties.$t = ((key: string) => key) as never
  const Slot = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) })
  const Alert = Vue.defineComponent({
    props: { title: String, actions: Array as () => Array<{ label: string, to: string }> },
    setup: props => () => Vue.h('div', [props.title, ...(props.actions ?? []).map(action => Vue.h('a', { href: action.to }, action.label))]),
  })
  for (const name of ['SharedStandalonePage', 'AuthLocaleToggle', 'AuthPasswordInput', 'UForm', 'UFormField', 'UButton']) app.component(name, Slot)
  app.component('UInput', Vue.defineComponent({
    inheritAttrs: false,
    props: { ui: Object },
    setup: (props, { attrs }) => () => Vue.h('input', { ...attrs, class: props.ui?.base }),
  }))
  app.component('UAlert', Alert)
  return renderToString(app)
}

describe('login page UX behaviors', () => {
  it.each([['rtl', 'text-end'], ['ltr', 'text-start']] as const)('aligns the username at the locale start with LTR credential order (%s)', async (direction, alignment) => {
    const html = await renderLogin({ direction })
    expect(html).toMatch(new RegExp(`<input[^>]*id="login"[^>]*class="${alignment}"`))
    expect(html).toMatch(/<input[^>]*id="login"[^>]*dir="ltr"/)
    expect(html).toContain('autocomplete="username"')
  })

  it.each([true, false])('uses the captured commercial mode for a verified login identity (SaaS=%s)', async customerCommercialEnabled => {
    const { state, navigateTo } = mountLogin(vi.fn(), { customerCommercialEnabled, next: '/settings/messaging' })
    await state.finishWith({
      id: 5, name: 'Sara', login: 'sara', email: 'sara@example.test', lang: 'ar', tz: 'Asia/Riyadh',
      role: 'employee', company: { id: 1, name: 'Company' }, companies: [{ id: 1, name: 'Company' }],
      home_company_id: 1, capabilities: ['mail.domain.manage'], home_capabilities: ['mail.domain.manage'], remembered: false,
      commercial: { schema_version: 1, mode: 'saas', self_service_available: false },
    })
    expect(navigateTo).toHaveBeenCalledWith(customerCommercialEnabled ? '/settings/messaging' : '/')
  })
  it('auto-sends the verification code when only one channel is usable', async () => {
    const fetch = vi.fn((url: string) => {
      if (url === '/api/auth/login') return Promise.resolve({ ok: false, mfa: 'code' })
      if (url === '/api/auth/device') return Promise.reject({ statusCode: 401 })
      if (url === '/api/auth/channels') return Promise.resolve({ channels: ['email'], sms_available: false, has_mobile: false, has_email: true })
      if (url === '/api/auth/code') return Promise.resolve({ channel: 'email', destination: 's***@acme.sa', resend_after: 60 })
      return Promise.resolve({})
    })
    const { state } = mountLogin(fetch)
    await state.submit()
    expect(state.step.value).toBe('code')
    expect(fetch).toHaveBeenCalledWith('/api/auth/code', { method: 'POST', body: { channel: 'email' } })
    expect(state.sent.value).toEqual({ channel: 'email', destination: 's***@acme.sa', resend_after: 60 })
    expect(state.wait.value).toEqual({ seconds: 60 })
  })

  it('does not auto-send when two channels are offered so the user picks SMS or email', async () => {
    let cooling = false
    const fetch = vi.fn((url: string, opts?: { body?: { channel?: string } }) => {
      if (url === '/api/auth/login') return Promise.resolve({ ok: false, mfa: 'code' })
      if (url === '/api/auth/device') return Promise.reject({ statusCode: 401 })
      if (url === '/api/auth/channels') return Promise.resolve({ channels: ['sms', 'email'], sms_available: true, has_mobile: true, has_email: true })
      if (url === '/api/auth/code') {
        if (cooling) return Promise.reject({ statusCode: 429, data: { code: 'resend_cooldown', details: { resend_after: 42 } } })
        const ch = opts?.body?.channel ?? 'sms'
        return Promise.resolve({ channel: ch, destination: ch === 'sms' ? '***011' : 's***@acme.sa', resend_after: 60 })
      }
      return Promise.resolve({})
    })
    const { state } = mountLogin(fetch)
    expect(state.formTitle.value).toBe('auth.signInTitle')
    expect(state.formSubtitle.value).toBe('auth.signInToContinue')

    await state.submit()
    expect(state.step.value).toBe('code')
    expect(state.sent.value).toBeNull()
    expect(fetch).not.toHaveBeenCalledWith('/api/auth/code', expect.anything())
    expect(state.formTitle.value).toBe('auth.channelTitle')
    expect(state.formSubtitle.value).toBe('auth.codeSub.choose')

    await state.sendCode()
    expect(state.formTitle.value).toBe('auth.enterCodeTitle')
    expect(state.formSubtitle.value).toBe('auth.codeSub.sms')

    const codeCallsBeforeSwitch = fetch.mock.calls.filter(([url]) => url === '/api/auth/code').length
    state.chooseChannel('email')
    expect(state.channel.value).toBe('email')
    expect(state.sent.value).toBeNull()
    expect(state.formTitle.value).toBe('auth.channelTitle')
    expect(state.formSubtitle.value).toBe('auth.codeSub.choose')
    expect(fetch.mock.calls.filter(([url]) => url === '/api/auth/code').length).toBe(codeCallsBeforeSwitch)

    // The server's cooldown is per account: inside it the other channel is refused too.
    cooling = true
    await state.sendCode()
    expect(state.sent.value).toBeNull()
    expect(state.wait.value).toEqual({ seconds: 42 })

    cooling = false
    await state.sendCode()
    expect(state.formTitle.value).toBe('auth.enterCodeTitle')
    expect(state.formSubtitle.value).toBe('auth.codeSub.email')
  })

  it('keeps the resend wait across a channel switch and a switch back', async () => {
    const fetch = vi.fn((url: string) => {
      if (url === '/api/auth/login') return Promise.resolve({ ok: false, mfa: 'code' })
      if (url === '/api/auth/device') return Promise.reject({ statusCode: 401 })
      if (url === '/api/auth/channels') return Promise.resolve({ channels: ['sms', 'email'], sms_available: true, has_mobile: true, has_email: true })
      if (url === '/api/auth/code') return Promise.resolve({ channel: 'sms', destination: '***011', resend_after: 60 })
      return Promise.resolve({})
    })
    const { state } = mountLogin(fetch)
    await state.submit()
    await state.sendCode()
    const running = state.wait.value

    state.chooseChannel('email')
    expect(state.wait.value).toBe(running)
    state.chooseChannel('sms')
    expect(state.wait.value).toBe(running)
  })

  it('shows auth.noChannelsAvailable when the account has zero usable channels', async () => {
    const fetch = vi.fn((url: string) => {
      if (url === '/api/auth/login') return Promise.resolve({ ok: false, mfa: 'code' })
      if (url === '/api/auth/device') return Promise.reject({ statusCode: 401 })
      if (url === '/api/auth/channels') return Promise.resolve({ channels: ['email'], sms_available: false, has_mobile: false, has_email: false })
      return Promise.resolve({})
    })
    const { state } = mountLogin(fetch)
    await state.submit()
    expect(state.step.value).toBe('password')
    expect(state.errorMessage.value).toBe('auth.noChannelsAvailable')
  })

  it('maps 429 rate_limited and 502/503 unavailable errors to their dedicated messages, never invalid_credentials', async () => {
    for (const [err, expected] of [
      [{ statusCode: 429, data: { code: 'rate_limited' } }, 'auth.rateLimited'],
      [{ statusCode: 429 }, 'auth.rateLimited'],
      [{ statusCode: 503, data: { code: 'unavailable' } }, 'auth.serviceUnavailable'],
      [{ statusCode: 502, data: { code: 'tenant_upstream_unavailable' } }, 'auth.serviceUnavailable'],
      [{ statusCode: 503 }, 'auth.serviceUnavailable'],
    ] as const) {
      const { state } = mountLogin(vi.fn().mockRejectedValue(err))
      await state.submit()
      expect(state.errorMessage.value).toBe(expected)
    }
  })

  it('says the code was not sent, never that it was, when the mail or SMS provider is down', async () => {
    for (const [code, message] of [['mail_unavailable', 'auth.codeNotSent'], ['sms_unavailable', 'auth.smsCodeNotSent']]) {
      const fetch = vi.fn((url: string) => {
        if (url === '/api/auth/login') return Promise.resolve({ ok: false, mfa: 'code' })
        if (url === '/api/auth/device') return Promise.reject({ statusCode: 401 })
        if (url === '/api/auth/channels') return Promise.resolve({ channels: ['email'], sms_available: false, has_mobile: false, has_email: true })
        if (url === '/api/auth/code') return Promise.reject({ statusCode: 503, data: { code } })
        return Promise.resolve({})
      })
      const { state } = mountLogin(fetch)
      await state.submit()
      expect(state.step.value).toBe('code')
      expect(state.sent.value).toBeNull()
      expect(state.errorMessage.value).toBe(message)
    }
  })

  it.each([
    ['tenant_suspended', 'auth.tenantSuspended'],
    ['demo_expired', 'auth.demoExpired'],
    ['anything_else', null],
  ])('explains on arrival why the session ended (reason=%s)', (reason, message) => {
    expect(mountLogin(vi.fn(), { reason }).state.errorMessage.value).toBe(message)
  })

  it('reports an expired demo refused at sign-in, and no other refusal', async () => {
    const expired = mountLogin(vi.fn().mockRejectedValue({ statusCode: 403, data: { code: 'demo_expired' } }))
    await expired.state.submit()
    expect(expired.reportSessionEnd).toHaveBeenCalledWith('demo_expired')
    expect(expired.state.errorMessage.value).toBe('auth.demoExpired')

    const suspended = mountLogin(vi.fn().mockRejectedValue({ statusCode: 403, data: { code: 'tenant_suspended' } }))
    await suspended.state.submit()
    expect(suspended.reportSessionEnd).not.toHaveBeenCalled()
  })

  it('says a demo host is a demo and links to the site demo page when one is configured', async () => {
    const linked = await renderLogin({ demoHost: true, demoSiteUrl: 'https://site.example/demo' })
    expect(linked).toContain('demo.loginNotice')
    expect(linked).toContain('href="https://site.example/demo"')
    const unlinked = await renderLogin({ demoHost: true })
    expect(unlinked).toContain('demo.loginNotice')
    expect(unlinked).not.toContain('href=')
    expect(await renderLogin({})).not.toContain('demo.loginNotice')
  })

  it('guards against duplicate submit while a login request is already in flight', async () => {
    let finishLogin: (value: unknown) => void = () => {}
    const fetch = vi.fn(() => new Promise((resolve) => { finishLogin = resolve }))
    const { state } = mountLogin(fetch)
    const first = state.submit()
    const second = state.submit()
    expect(fetch).toHaveBeenCalledTimes(1)
    finishLogin({ ok: true })
    await Promise.all([first, second])
  })

  it('composes a non-duplicated document title for both branded and unbranded workspaces across steps', () => {
    const branded = mountLogin(vi.fn(), { branding: { name: 'Acme', logo_url: null } })
    expect(branded.headTitle()).toBe('auth.signInTitle — Acme')
    branded.state.step.value = 'code'
    expect(branded.headTitle()).toBe('auth.codeTitle — Acme')

    const unbranded = mountLogin(vi.fn(), { branding: null })
    expect(unbranded.headTitle()).toBe('auth.signInTitle — app.productName')
    unbranded.state.step.value = 'code'
    expect(unbranded.headTitle()).toBe('auth.codeTitle — app.productName')
  })

  it('exposes the find-workspace link only on shared SaaS when commercial + origin are configured', () => {
    const shared = mountLogin(vi.fn(), {
      isServer: true,
      tenancyMode: 'shared',
      customerCommercialEnabled: true,
      customerCommercialPublicOrigin: 'https://app.liwan.example',
    }).state
    expect(shared.findWorkspaceHref.value).toBe('https://app.liwan.example/find-workspace')

    for (const disabled of [
      { tenancyMode: 'dedicated', customerCommercialEnabled: true, customerCommercialPublicOrigin: 'https://app.liwan.example' },
      { tenancyMode: 'shared', customerCommercialEnabled: false, customerCommercialPublicOrigin: 'https://app.liwan.example' },
      { tenancyMode: 'shared', customerCommercialEnabled: true, customerCommercialPublicOrigin: '' },
      { tenancyMode: 'shared', customerCommercialEnabled: true, customerCommercialPublicOrigin: 'javascript:alert(1)' },
      { isServer: false, tenancyMode: 'shared', customerCommercialEnabled: true, customerCommercialPublicOrigin: 'https://app.liwan.example' },
    ] satisfies MountLoginOptions[]) {
      expect(mountLogin(vi.fn(), disabled).state.findWorkspaceHref.value).toBeNull()
    }
  })
})
