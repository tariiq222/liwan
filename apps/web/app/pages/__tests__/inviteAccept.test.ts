import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import ts from 'typescript'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MIN_PASSWORD_LENGTH } from '@liwan/contracts'
import { discoverLocaleFiles } from '@liwan/ui/i18n/localeFiles'
import { displayNameFromEmail, mergeQuickSetupDraft } from '../../components/auth/quickSetup'

const root = resolve(import.meta.dirname, '../../..')
const read = (p: string) => readFileSync(resolve(root, p), 'utf8')
const page = read('app/pages/invite/accept.vue')
const transpile = (s: string) => ts.transpileModule(s, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
const stripImports = (s: string) => s.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')

function makeStorage(initial: Record<string, string> = {}) {
  const map = new Map<string, string>(Object.entries(initial))
  return {
    getItem: vi.fn((key: string) => map.get(key) ?? null),
    setItem: vi.fn((key: string, value: string) => { map.set(key, value) }),
    removeItem: vi.fn((key: string) => { map.delete(key) }),
  }
}

async function mountInviteAccept(
  acceptHandler: () => Promise<unknown>,
  opts: {
    checkResponse?: Record<string, unknown>
    activateTrial?: () => Promise<{ state: string; trial_ends_at?: string }>
    trialActivation?: () => Promise<{ state: string; trial_ends_at?: string }>
    apiHandler?: (url: string, options?: Record<string, unknown>) => Promise<unknown>
    meValue?: Record<string, unknown> | null
    canManageSubscription?: boolean
  } = {},
) {
  const storage = makeStorage()
  const replaceState = vi.fn()
  vi.stubGlobal('sessionStorage', storage)
  vi.stubGlobal('history', { replaceState })
  vi.stubGlobal('window', { location: { hash: '#token=tok-123', pathname: '/invite/accept', search: '' } })

  const mounted: Array<() => Promise<void>> = []
  const unmounted: Array<() => void> = []
  const fetch = vi.fn((url: string) => (url.endsWith('/check') ? Promise.resolve(opts.checkResponse ?? { usable: true }) : acceptHandler()))
  const apiCalls: Array<{ url: string; options?: Record<string, unknown> }> = []
  const $api = vi.fn((url: string, options?: Record<string, unknown>) => {
    apiCalls.push({ url, options })
    return opts.apiHandler ? opts.apiHandler(url, options) : Promise.resolve({ ok: true })
  })
  const router = { replace: vi.fn(async () => {}) }
  const trialChecked = Vue.ref<number | null>(null)
  const me = Vue.ref<Record<string, unknown> | null>(opts.meValue ?? { id: 42, login: 'founder@acme.sa', company: { id: 7 } })
  const refresh = vi.fn(async () => {})
  const activateTrial = vi.fn(opts.activateTrial ?? (async () => ({ state: 'ready' })))
  const trialActivation = vi.fn(opts.trialActivation ?? (async () => ({ state: 'ready' })))

  const filename = resolve(root, 'app/pages/invite/accept.vue')
  const descriptor = parse(page, { filename }).descriptor
  const script = stripImports(compileScript(descriptor, { id: 'invite-accept-behavioral' }).content).replace('export default', 'return')
  const bindings = {
    MIN_PASSWORD_LENGTH,
    formatDateTime: (iso: string) => `on:${iso}`,
    displayNameFromEmail,
    mergeQuickSetupDraft,
    _defineComponent: Vue.defineComponent, computed: Vue.computed, ref: Vue.ref,
    onMounted: (fn: () => Promise<void>) => mounted.push(fn),
    onBeforeUnmount: (fn: () => void) => unmounted.push(fn),
    definePageMeta: () => {}, useHead: () => {}, useHydrated: () => Vue.ref(true),
    useI18n: () => ({ t: (key: string) => key }),
    useBranding: () => ({ branding: Vue.ref(null) }),
    useRequestURL: () => new URL('https://acme.liwan.example/invite/accept'),
    useRouter: () => router,
    useMe: () => ({ me, refresh }),
    useCustomerCapabilities: () => ({ can: () => opts.canManageSubscription ?? true }),
    useSubscriptionApi: () => ({ activateTrial, trialActivation }),
    useTrialActivationChecked: () => trialChecked,
    useApi: () => ({ $api }),
    $fetch: fetch,
  }
  const state = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings)).setup({}, { expose: () => {} })
  await mounted[0]!()
  return { state, storage, fetch, router, trialChecked, refresh, activateTrial, trialActivation, $api, apiCalls, unmount: () => unmounted.forEach(fn => fn()) }
}

afterEach(() => { vi.unstubAllGlobals() })

describe('invite accept page', () => {
  it('is public, uses split standalone layout, reads the token from the hash and uses UFormField', () => {
    expect(page).toContain('<SharedStandalonePage')
    expect(page).toContain('variant="split"')
    expect(page).not.toContain('<main')
    expect(page).toContain('window.location.hash')
    expect(page).toContain('history.replaceState')
    expect(page).toContain('sessionStorage')
    expect(page).not.toContain('route.query.token')
    expect(page).toContain('MIN_PASSWORD_LENGTH')
    expect(page.match(/<UFormField/g)?.length).toBe(2)
    expect(page).toContain('useHydrated')
    expect(page).toContain("access: 'public'")
  })
  it('handles invalid, finalizing, unavailable and success states with login link', () => {
    for (const s of ['invalid', 'finalizing', 'success']) expect(page).toContain(`'${s}'`)
    expect(page).toContain("path: '/login'")
    expect(page).not.toMatch(/console\./)
  })
  it('keeps the form for a refused password or a running acceptance and stops on an unavailable account', () => {
    for (const code of ['password_rejected', 'in_progress', 'account_unavailable']) expect(page).toContain(`'${code}'`)
    expect(page).toContain("state === 'accountUnavailable'")
    expect(page).toMatch(/<form v-else-if="state === 'form'"[\s\S]*v-if="formError"[\s\S]*<\/form>/)
  })
  it('keeps the form and the typed password on a 503 or network failure and offers retry', () => {
    expect(page).toContain("formError.value = 'unavailable'; keepPassword = true")
    expect(page).toContain('if (!keepPassword)')
    expect(page).toContain("t('invite.retry')")
    expect(page).not.toContain("state.value = 'unavailable'")
    expect(page).toMatch(/<form v-else-if="state === 'form'"[\s\S]*v-if="formError"[\s\S]*<\/form>/)
  })
  it('checks the link before showing the form and falls back to the form when the check is unavailable', () => {
    expect(page).toContain("'/api/invitations/check'")
    expect(page).toContain('if (res?.usable === true)')
    expect(page).toMatch(/catch \{\s*state\.value = 'form'/)
    expect(page).toContain('v-if="state === \'checking\'"')
    expect(page).toMatch(/<form v-else-if="state === 'form'"/)
  })
  it('offers sign-in and forgot-password when the link cannot be used, and starts in checking for SSR safety', () => {
    expect(page).toContain("ref<'checking' | 'form' | 'finalizing' | 'invalid' | 'accountUnavailable' | 'success'>('checking')")
    expect(page).toContain("state === 'invalid'")
    expect(page).not.toContain("'/api/invitations/reissue'")
    expect(page).not.toContain('invite.resend')
    expect(page).toContain('to="/login"')
    expect(page).toContain('to="/forgot-password"')
    expect(page).not.toMatch(/console\./)
  })
  it('no longer links the sign-in page to a new-invitation request', () => {
    const login = read('app/pages/login.vue')
    expect(login).not.toContain('inviteRequestable')
    expect(login).not.toContain('invite.didNotReceive')
  })
  it('prefills the login page username from ?login, sanitized', () => {
    const login = read('app/pages/login.vue')
    expect(login).toContain('route.query.login')
    expect(login).toMatch(/reactive\(\{ login: queryLogin/)
    expect(login).toContain('.slice(0, 128)')
  })
  it('keeps the form, sessionStorage token and typed password on transient 429/5xx/network failures', async () => {
    const transientErrors = [
      { statusCode: 429, data: { code: 'rate_limited' } },
      { statusCode: 500 },
      { response: { status: 502 } },
      { statusCode: 504 },
      new TypeError('Failed to fetch'),
    ]
    for (const err of transientErrors) {
      const { state, storage } = await mountInviteAccept(() => Promise.reject(err))
      state.password.value = 'A-long-enough-secret-1'
      state.confirm.value = 'A-long-enough-secret-1'
      await state.submit()
      expect(state.state.value).toBe('form')
      expect(state.formError.value).toBe('unavailable')
      expect(storage.getItem('liwan:invite:token')).toBe('tok-123')
      expect(storage.removeItem).not.toHaveBeenCalled()
      expect(state.password.value).toBe('A-long-enough-secret-1')
      expect(state.confirm.value).toBe('A-long-enough-secret-1')
    }
  })

  it('clears the sessionStorage token and moves to invalid only on real 4xx token rejections', async () => {
    for (const err of [{ statusCode: 400, data: { code: 'invalid_invitation' } }, { statusCode: 410 }]) {
      const { state, storage } = await mountInviteAccept(() => Promise.reject(err))
      state.password.value = 'A-long-enough-secret-1'
      state.confirm.value = 'A-long-enough-secret-1'
      await state.submit()
      expect(state.state.value).toBe('invalid')
      expect(storage.removeItem).toHaveBeenCalledWith('liwan:invite:token')
      expect(storage.getItem('liwan:invite:token')).toBeNull()
      expect(state.password.value).toBe('')
      expect(state.confirm.value).toBe('')
    }
  })

  it('activates trial in-place, applies quick setup draft best-effort, and navigates directly to / when signed_in is true', async () => {
    const { state, router, trialChecked, activateTrial, apiCalls } = await mountInviteAccept(
      () => Promise.resolve({
        login: 'founder@acme.sa',
        signed_in: true,
        setup_draft: {
          company_registry: '1010123456',
          vat: '300123456789003',
          city: 'الرياض',
          team_emails: ['sara.ahmed@acme.sa', 'founder@acme.sa'],
        },
      }),
      {
        checkResponse: { usable: true, mode: 'founder', has_setup_draft: true },
        apiHandler: async (url) => {
          if (url === '/api/v1/admin/roles') {
            return {
              items: [
                { id: 1, key: 'finance_accountant', assignable: true, protected: true },
                { id: 2, key: 'system_admin', assignable: true, protected: true },
                { id: 9, key: 'employee', assignable: true, protected: true },
                { id: 12, key: 'vendor_support', assignable: false, protected: true },
              ],
            }
          }
          return { ok: true }
        },
      },
    )

    expect(state.isFounder.value).toBe(true)
    expect(state.hasSetupDraft.value).toBe(true)

    state.password.value = 'A-long-enough-secret-1'
    state.confirm.value = 'A-long-enough-secret-1'
    await state.submit()

    expect(state.state.value).toBe('finalizing')
    expect(activateTrial).toHaveBeenCalledOnce()
    expect(trialChecked.value).toBe(42)
    expect(apiCalls).toContainEqual({
      url: '/api/v1/setup/progress',
      options: { method: 'PUT', body: { step: 'apps', outcome: 'done' } },
    })
    expect(apiCalls).toContainEqual({
      url: '/api/v1/admin/company',
      options: {
        method: 'PATCH',
        body: { company_registry: '1010123456', vat: '300123456789003', vat_registered: true, city: 'الرياض' },
      },
    })
    expect(apiCalls).toContainEqual({
      url: '/api/v1/setup/progress',
      options: { method: 'PUT', body: { step: 'company', outcome: 'done' } },
    })
    expect(apiCalls).toContainEqual({
      url: '/api/v1/admin/users',
      options: {
        method: 'POST',
        body: {
          name: 'Sara Ahmed',
          login: 'sara.ahmed@acme.sa',
          assignments: [{ role_id: 9, scope: { kind: 'company', id: 7 } }],
        },
      },
    })
    expect(apiCalls).toContainEqual({
      url: '/api/v1/setup/progress',
      options: { method: 'PUT', body: { step: 'team', outcome: 'done' } },
    })
    expect(router.replace).toHaveBeenCalledWith('/')
  })

  it('skips inviting teammates when the built-in employee role is missing or not assignable', async () => {
    for (const roles of [
      [{ id: 1, key: 'finance_accountant', assignable: true, protected: true }, { id: 2, key: 'system_admin', assignable: true, protected: true }],
      [{ id: 1, key: 'finance_accountant', assignable: true, protected: true }, { id: 9, key: 'employee', assignable: false, protected: true }],
    ]) {
      const { state, router, apiCalls } = await mountInviteAccept(
        () => Promise.resolve({
          login: 'founder@acme.sa',
          signed_in: true,
          setup_draft: { team_emails: ['teammate@acme.sa'] },
        }),
        {
          checkResponse: { usable: true, mode: 'founder', has_setup_draft: true },
          apiHandler: async (url) => (url === '/api/v1/admin/roles' ? { items: roles } : { ok: true }),
        },
      )
      state.password.value = 'A-long-enough-secret-1'
      state.confirm.value = 'A-long-enough-secret-1'
      await state.submit()
      expect(apiCalls.some(call => call.url === '/api/v1/admin/users')).toBe(false)
      expect(apiCalls.some(call => call.url === '/api/v1/setup/progress' && (call.options?.body as { step?: string })?.step === 'team')).toBe(false)
      expect(router.replace).toHaveBeenCalledWith('/')
    }
  })

  it('never blocks entering / when best-effort company or team setup calls fail', async () => {
    const { state, router } = await mountInviteAccept(
      () => Promise.resolve({
        login: 'founder@acme.sa',
        signed_in: true,
        setup_draft: { vat: '300123456789003', team_emails: ['a@acme.sa'] },
      }),
      {
        checkResponse: { usable: true, mode: 'founder', has_setup_draft: false },
        apiHandler: async () => { throw new Error('temporary failure') },
      },
    )

    state.password.value = 'A-long-enough-secret-1'
    state.confirm.value = 'A-long-enough-secret-1'
    await state.submit()
    expect(router.replace).toHaveBeenCalledWith('/')
  })

  it('uses logical properties only and registers both locales', () => {
    expect(page).not.toMatch(/\b(ml|mr|pl|pr)-\d/)
    const files = discoverLocaleFiles(resolve(root, 'i18n/locales'))
    expect(files.ar).toContain('ar/invite.json'); expect(files.en).toContain('en/invite.json')
    const keys = (l: string) => Object.keys(JSON.parse(read(`i18n/locales/${l}/invite.json`)).invite).sort()
    expect(keys('ar')).toEqual(keys('en'))
  })
})
