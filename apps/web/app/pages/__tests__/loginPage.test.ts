import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import ts from 'typescript'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { LoginChannelsSchema, LoginStepSchema, LoginVerifyResultSchema } from '@liwan/contracts'
import { errorCode, errorKey, errorSeconds, errorStatus, offeredChannels, preferredChannel } from '../../components/auth/loginFlow'
import { findWorkspaceUrlFromOrigin } from '../../components/auth/workspaceHost'
import { postLoginPath } from '../../utils/accessPolicy'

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
  hydrated?: boolean
  branding?: { name: string; logo_url: string | null } | null
  isServer?: boolean
  tenancyMode?: string
  customerCommercialEnabled?: boolean | string
  publicSignupEnabled?: boolean | string
  customerCommercialPublicOrigin?: string
}

function mountLogin(fetch: ReturnType<typeof vi.fn>, options: MountLoginOptions = {}) {
  if (options.tenancyMode === undefined) delete process.env.LIWAN_TENANCY_MODE
  else process.env.LIWAN_TENANCY_MODE = options.tenancyMode
  const descriptor = parse(source, { filename }).descriptor
  const script = stripImports(compileScript(descriptor, { id: 'login-page' }).content)
    .replace(/\bimport\.meta\.server\b/g, '__isServer')
    .replace('export default', 'return')
  const navigateTo = vi.fn()
  const refresh = vi.fn().mockResolvedValue(undefined)
  let headFactory: (() => { title: string }) | undefined
  const bindings = {
    __isServer: options.isServer ?? true,
    LoginChannelsSchema, LoginStepSchema, LoginVerifyResultSchema,
    LoginCodeStep: {},
    errorCode, errorKey, errorSeconds, errorStatus, offeredChannels, preferredChannel, findWorkspaceUrlFromOrigin, postLoginPath,
    _defineComponent: Vue.defineComponent, computed: Vue.computed, reactive: Vue.reactive, ref: Vue.ref,
    onBeforeMount: () => {}, onMounted: () => {},
    definePageMeta: () => {},
    useHead: (fn: () => { title: string }) => { headFactory = fn },
    useHydrated: () => Vue.ref(options.hydrated ?? true),
    useI18n: () => ({ t: (key: string) => key }),
    useBranding: () => ({ branding: Vue.ref(options.branding ?? null) }),
    useRoute: () => ({ query: {} }),
    useRequestURL: () => new URL('https://acme.liwan.example/login'),
    useState: <T>(_key: string, init: () => T) => Vue.ref(init()),
    useRuntimeConfig: () => ({
      customerCommercialEnabled: options.customerCommercialEnabled ?? false,
      publicSignupEnabled: options.publicSignupEnabled ?? false,
      customerCommercialPublicOrigin: options.customerCommercialPublicOrigin ?? '',
    }),
    useMe: () => ({ me: Vue.ref(null), refresh }),
    navigateTo,
    $fetch: fetch,
  }
  const state = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings)).setup({}, { expose: () => {} })
  state.state.login = 'sara@acme.sa'
  state.state.password = 'secret-password'
  return { state, navigateTo, headTitle: () => headFactory?.().title }
}

describe('login page UX behaviors', () => {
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
    const fetch = vi.fn((url: string) => {
      if (url === '/api/auth/login') return Promise.resolve({ ok: false, mfa: 'code' })
      if (url === '/api/auth/device') return Promise.reject({ statusCode: 401 })
      if (url === '/api/auth/channels') return Promise.resolve({ channels: ['sms', 'email'], sms_available: true, has_mobile: true, has_email: true })
      return Promise.resolve({})
    })
    const { state } = mountLogin(fetch)
    await state.submit()
    expect(state.step.value).toBe('code')
    expect(state.sent.value).toBeNull()
    expect(fetch).not.toHaveBeenCalledWith('/api/auth/code', expect.anything())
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

  it('exposes the find-workspace link only on shared SaaS when commercial + public signup + origin are configured', () => {
    const shared = mountLogin(vi.fn(), {
      isServer: true,
      tenancyMode: 'shared',
      customerCommercialEnabled: true,
      publicSignupEnabled: true,
      customerCommercialPublicOrigin: 'https://app.liwan.example',
    }).state
    expect(shared.findWorkspaceHref.value).toBe('https://app.liwan.example/find-workspace')

    for (const disabled of [
      { tenancyMode: 'dedicated', customerCommercialEnabled: true, publicSignupEnabled: true, customerCommercialPublicOrigin: 'https://app.liwan.example' },
      { tenancyMode: 'shared', customerCommercialEnabled: false, publicSignupEnabled: true, customerCommercialPublicOrigin: 'https://app.liwan.example' },
      { tenancyMode: 'shared', customerCommercialEnabled: true, publicSignupEnabled: false, customerCommercialPublicOrigin: 'https://app.liwan.example' },
      { tenancyMode: 'shared', customerCommercialEnabled: true, publicSignupEnabled: true, customerCommercialPublicOrigin: '' },
      { tenancyMode: 'shared', customerCommercialEnabled: true, publicSignupEnabled: true, customerCommercialPublicOrigin: 'javascript:alert(1)' },
      { isServer: false, tenancyMode: 'shared', customerCommercialEnabled: true, publicSignupEnabled: true, customerCommercialPublicOrigin: 'https://app.liwan.example' },
    ] satisfies MountLoginOptions[]) {
      expect(mountLogin(vi.fn(), disabled).state.findWorkspaceHref.value).toBeNull()
    }
  })
})
