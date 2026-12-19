import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import ts from 'typescript'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MIN_PASSWORD_LENGTH } from '@liwan/contracts'
import { discoverLocaleFiles } from '@liwan/ui/i18n/localeFiles'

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

async function mountInviteAccept(acceptHandler: () => Promise<unknown>) {
  const storage = makeStorage()
  const replaceState = vi.fn()
  vi.stubGlobal('sessionStorage', storage)
  vi.stubGlobal('history', { replaceState })
  vi.stubGlobal('window', { location: { hash: '#token=tok-123', pathname: '/invite/accept', search: '' } })

  const mounted: Array<() => Promise<void>> = []
  const fetch = vi.fn((url: string) => (url.endsWith('/check') ? Promise.resolve({ usable: true }) : acceptHandler()))
  const filename = resolve(root, 'app/pages/invite/accept.vue')
  const descriptor = parse(page, { filename }).descriptor
  const script = stripImports(compileScript(descriptor, { id: 'invite-accept-behavioral' }).content).replace('export default', 'return')
  const bindings = {
    MIN_PASSWORD_LENGTH,
    _defineComponent: Vue.defineComponent, computed: Vue.computed, ref: Vue.ref,
    onMounted: (fn: () => Promise<void>) => mounted.push(fn),
    definePageMeta: () => {}, useHead: () => {}, useHydrated: () => Vue.ref(true),
    useI18n: () => ({ t: (key: string) => key }),
    useBranding: () => ({ branding: Vue.ref(null) }),
    $fetch: fetch,
  }
  const state = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings)).setup({}, { expose: () => {} })
  await mounted[0]!()
  return { state, storage, fetch }
}

afterEach(() => { vi.unstubAllGlobals() })

describe('invite accept page', () => {
  it('is public, reads the token from the hash and uses UFormField', () => {
    expect(page).toContain('<SharedStandalonePage')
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
  it('handles invalid, unavailable and success states with login link', () => {
    for (const s of ['invalid', 'success']) expect(page).toContain(`'${s}'`)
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
    expect(page).toContain("if (res?.usable === true)")
    expect(page).toMatch(/catch \{\s*state\.value = 'form'/)
    expect(page).toContain("v-if=\"state === 'checking'\"")
    expect(page).toMatch(/<form v-else-if="state === 'form'"/)
  })
  it('offers sign-in and forgot-password when the link cannot be used, and starts in checking for SSR safety', () => {
    expect(page).toContain("ref<'checking' | 'form' | 'invalid' | 'accountUnavailable' | 'success'>('checking')")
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
      { status: 500 },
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

  it('uses logical properties only and registers both locales', () => {
    expect(page).not.toMatch(/\b(ml|mr|pl|pr)-\d/)
    const files = discoverLocaleFiles(resolve(root, 'i18n/locales'))
    expect(files.ar).toContain('ar/invite.json'); expect(files.en).toContain('en/invite.json')
    const keys = (l: string) => Object.keys(JSON.parse(read(`i18n/locales/${l}/invite.json`)).invite).sort()
    expect(keys('ar')).toEqual(keys('en'))
  })
})
