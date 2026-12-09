import { readFileSync } from 'node:fs'
import { MeSchema } from '@liwan/contracts'
import { createError as createH3Error } from 'h3'
import { createFetch, FetchError } from 'ofetch'
import ts from 'typescript'
import { ref } from 'vue'
import { expect, it, vi } from 'vitest'
import { isSchemaError } from '../../composables/useMe'
import { postLoginPath as realPostLoginPath, type AccessIdentity } from '../../utils/accessPolicy'

function deferred() {
  let resolve!: () => void
  const promise = new Promise<void>(done => { resolve = done })
  return { promise, resolve }
}

function loadGuard(client = true, suspended = false, hydrating = false, saas = false, initialError: unknown = null) {
  const ready = deferred()
  const notification = deferred()
  const me = ref<unknown>(suspended ? null : { id: 1, ...(saas ? { commercial: { mode: 'saas' } } : {}) })
  const error = ref<unknown>(suspended ? { statusCode: 403, data: { code: 'tenant_suspended' } } : initialError)
  const refresh = vi.fn(async () => { me.value = { id: 2 } })
  const callHook = vi.fn(() => notification.promise)
  const canReachPath = vi.fn(() => true)
  const appRootFallback = vi.fn((): string | null => null)
  const planDenialCode = vi.fn((): string | null => null)
  const postLoginPath = vi.fn((_identity: AccessIdentity, _next?: unknown): string => '/')
  const checked = ref<number | null>(null)
  const trialActivation = vi.fn(async (): Promise<{ state: string }> => ({ state: 'waiting' }))
  const readyDestination = vi.fn(async (_identity: unknown, next: string) => next)
  const bindings = {
    useRuntimeConfig: () => ({ public: { customerCommercialEnabled: true } }),
    useTrialActivationChecked: () => checked,
    useSubscriptionApi: () => ({ trialActivation }),
    useTrialReadyDestination: () => readyDestination,
    useCustomerCapabilities: () => ({ can: () => true }),
    defineNuxtRouteMiddleware: (handler: unknown) => handler,
    useNuxtApp: () => ({ $i18n: { t: (key: string) => key }, callHook, isHydrating: hydrating, payload: { serverRendered: true } }),
    useMe: () => ({ me, error, ready: ready.promise, refresh }),
    canReachPath,
    appRootFallback,
    planDenialCode,
    postLoginPath,
    isLoggedOutError: (cause: unknown) => suspended || [401, 403].includes((cause as { statusCode?: number } | null)?.statusCode ?? 0),
    isTenantSuspendedError: () => suspended,
    isSchemaError,
    createError: (input: object) => Object.assign(new Error(), input),
    navigateTo: vi.fn(),
  }
  const source = readFileSync(new URL('../auth.global.ts', import.meta.url), 'utf8')
    .replace(/^import[^\n]*\n/gm, '')
    .replaceAll('import.meta.client', String(client))
    .replace('export default', 'return')
  const code = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText
  const guard = new Function(...Object.keys(bindings), code)(...Object.values(bindings)) as (to: { path: string; fullPath: string; query?: Record<string, unknown>; meta?: { access?: string } }) => Promise<unknown>
  return { ...bindings, me, error, trialActivation, guard, ready, notification, refresh, callHook, canReachPath, appRootFallback, planDenialCode, postLoginPath, checked, readyDestination }
}

it('publishes the actual client target before readiness and waits for listeners before refreshing identity', async () => {
  const view = loadGuard()
  const to = { path: '/projects/2/finance/51', fullPath: '/projects/2/finance/51?q=budget' }
  const navigation = view.guard(to)
  expect(view.callHook).toHaveBeenCalledWith('liwan:navigation:start', to)
  view.ready.resolve()
  await Promise.resolve()
  expect(view.refresh).not.toHaveBeenCalled()
  view.notification.resolve()
  await navigation
  expect(view.refresh).toHaveBeenCalledTimes(1)
  expect(view.canReachPath).toHaveBeenCalledWith({ id: 2 }, to.path)
})

it('still rejects a forbidden destination using the refreshed identity', async () => {
  const view = loadGuard()
  view.canReachPath.mockReturnValue(false)
  view.notification.resolve()
  view.ready.resolve()
  await expect(view.guard({ path: '/hr', fullPath: '/hr' })).rejects.toMatchObject({ statusCode: 403 })
  expect(view.refresh).toHaveBeenCalledTimes(1)
  expect(view.canReachPath).toHaveBeenCalledWith({ id: 2 }, '/hr')
})

it('names the plan, not permissions, when the plan closes the page', async () => {
  const view = loadGuard()
  view.canReachPath.mockReturnValue(false)
  view.planDenialCode.mockReturnValue('feature_not_included')
  view.notification.resolve()
  view.ready.resolve()
  await expect(view.guard({ path: '/hr', fullPath: '/hr' })).rejects.toMatchObject({ statusCode: 403, data: { code: 'feature_not_included' } })
})

it('marks a permission closure as forbidden', async () => {
  const view = loadGuard()
  view.canReachPath.mockReturnValue(false)
  view.notification.resolve()
  view.ready.resolve()
  await expect(view.guard({ path: '/hr', fullPath: '/hr' })).rejects.toMatchObject({ statusCode: 403, data: { code: 'forbidden' } })
})

it('does not publish a client navigation or refresh identity during SSR', async () => {
  const view = loadGuard(false)
  view.ready.resolve()
  await view.guard({ path: '/projects', fullPath: '/projects' })
  expect(view.callHook).not.toHaveBeenCalled()
  expect(view.refresh).not.toHaveBeenCalled()
  expect(view.canReachPath).toHaveBeenCalledWith({ id: 1 }, '/projects')
})

it('sends a session the API ended for a suspended tenant to the login page with the reason', async () => {
  const view = loadGuard(false, true)
  view.ready.resolve()
  await view.guard({ path: '/projects', fullPath: '/projects?q=x' })
  expect(view.navigateTo).toHaveBeenCalledWith({ path: '/login', query: { reason: 'tenant_suspended' } })
})

it('opens a public page without waiting for, or depending on, the identity', async () => {
  const view = loadGuard(true, true)
  await view.guard({ path: '/pay/invoice/7', fullPath: '/pay/invoice/7?access_token=x', meta: { access: 'public' } })
  expect(view.callHook).not.toHaveBeenCalled()
  expect(view.navigateTo).not.toHaveBeenCalled()
})

it('sends a signed-in visitor of a guest page home and lets a signed-out one stay', async () => {
  const signedIn = loadGuard()
  signedIn.notification.resolve()
  signedIn.ready.resolve()
  await signedIn.guard({ path: '/login', fullPath: '/login', meta: { access: 'guest' } })
  expect(signedIn.navigateTo).toHaveBeenCalledWith('/')
  const signedOut = loadGuard(true, true)
  signedOut.notification.resolve()
  signedOut.ready.resolve()
  // The identity that left this browser had a settled trial check: the sign-in page opens it again.
  signedOut.checked.value = 1
  await signedOut.guard({ path: '/login', fullPath: '/login', meta: { access: 'guest' } })
  expect(signedOut.navigateTo).not.toHaveBeenCalled()
  expect(signedOut.checked.value).toBeNull()
})

it('preserves a safe reachable ?next deep-link when an already-authenticated visitor opens /login', async () => {
  const view = loadGuard(false)
  view.me.value = { id: 2, capabilities: ['pmo.projects.read'] }
  view.postLoginPath.mockImplementation(realPostLoginPath)
  view.ready.resolve()
  await view.guard({ path: '/login', fullPath: '/login?next=/projects/5', query: { next: '/projects/5' }, meta: { access: 'guest' } })
  expect(view.navigateTo).toHaveBeenCalledWith('/projects/5')
})

it.each([
  'https://evil.example/phish',
  '//evil.example/phish',
  '/\\evil.example',
  'javascript:alert(1)',
  '/login',
  '/hr',
])('rejects unsafe or unreachable ?next=%j for a signed-in visitor of /login and falls back to /', async (next) => {
  const view = loadGuard(false)
  view.me.value = { id: 2, capabilities: ['pmo.projects.read'] }
  view.postLoginPath.mockImplementation(realPostLoginPath)
  view.ready.resolve()
  await view.guard({ path: '/login', fullPath: `/login?next=${encodeURIComponent(next)}`, query: { next }, meta: { access: 'guest' } })
  expect(view.navigateTo).toHaveBeenCalledWith('/')
})

it('replaces an app root the identity cannot open with its first allowed page', async () => {
  const view = loadGuard()
  view.appRootFallback.mockReturnValue('/finance/payments')
  view.notification.resolve()
  view.ready.resolve()
  await view.guard({ path: '/finance', fullPath: '/finance' })
  expect(view.appRootFallback).toHaveBeenCalledWith({ id: 2 }, '/finance')
  expect(view.navigateTo).toHaveBeenCalledWith('/finance/payments', { replace: true })
  expect(view.canReachPath).not.toHaveBeenCalled()
})

it('reuses the already checked server identity during initial hydration', async () => {
  const view = loadGuard(true, false, true)
  view.ready.resolve(); view.notification.resolve()
  await view.guard({ path: '/projects', fullPath: '/projects' })
  expect(view.refresh).not.toHaveBeenCalled()
  expect(view.canReachPath).toHaveBeenCalledWith({ id: 1 }, '/projects')
})

it('sends an authenticated signup administrator to trial setup before applying the app route gates', async () => {
  const view = loadGuard(false, false, false, true)
  view.ready.resolve()
  await view.guard({ path: '/crm', fullPath: '/crm' })
  expect(view.trialActivation).toHaveBeenCalledOnce()
  expect(view.navigateTo).toHaveBeenCalledWith({ path: '/subscription/activate', query: { next: '/crm' } }, { replace: true })
  expect(view.canReachPath).not.toHaveBeenCalled()
})

it('honours a settled check on the server: a reload does not send the founder to the activation page again', async () => {
  // The settled identity comes from the session cookie, which the server reads: no client storage is involved.
  const view = loadGuard(false, false, false, true)
  view.checked.value = 1
  view.ready.resolve()
  await view.guard({ path: '/crm', fullPath: '/crm' })
  expect(view.trialActivation).not.toHaveBeenCalled()
  expect(view.navigateTo).not.toHaveBeenCalled()
})

it('keeps the navigation when the trial check itself cannot answer, and leaves the check open', async () => {
  const view = loadGuard(false, false, false, true)
  view.trialActivation.mockRejectedValueOnce(new Error('offline'))
  view.ready.resolve()
  await view.guard({ path: '/crm', fullPath: '/crm' })
  // No answer is not a state: the founder is not sent to the activation page, which would fire an activation on a guess.
  expect(view.navigateTo).not.toHaveBeenCalled()
  // The check stays open: the next full load asks again instead of treating the outage as "nothing to activate".
  expect(view.checked.value).toBeNull()
  expect(view.canReachPath).toHaveBeenCalledWith({ id: 1, commercial: { mode: 'saas' } }, '/crm')
})

it('a vendor-onboarded workspace without a commercial customer record keeps the navigation and settles the check', async () => {
  // `GET trial/activation` answers 404 for that workspace: there is nothing to activate, so it is not a failed read.
  const view = loadGuard(false, false, false, true)
  view.trialActivation.mockRejectedValueOnce(Object.assign(new Error('not_found'), { statusCode: 404, data: { code: 'not_found' } }))
  view.ready.resolve()
  await view.guard({ path: '/crm', fullPath: '/crm' })
  expect(view.navigateTo).not.toHaveBeenCalled()
  expect(view.checked.value).toBe(1)
  expect(view.canReachPath).toHaveBeenCalledWith({ id: 1, commercial: { mode: 'saas' } }, '/crm')
})

it('a server failure of the trial read keeps the navigation and the check open', async () => {
  const view = loadGuard(false, false, false, true)
  view.trialActivation.mockRejectedValueOnce(Object.assign(new Error('server'), { statusCode: 500, data: { code: 'internal' } }))
  view.ready.resolve()
  await view.guard({ path: '/crm', fullPath: '/crm' })
  expect(view.navigateTo).not.toHaveBeenCalled()
  expect(view.checked.value).toBeNull()
})

it('a 503 commercial_unavailable from the trial read keeps the navigation and the check open', async () => {
  // The control plane being down is exactly the failure that must not send every founder to the activation page.
  const view = loadGuard(false, false, false, true)
  view.trialActivation.mockRejectedValueOnce(Object.assign(new Error('unavailable'), { statusCode: 503, data: { code: 'commercial_unavailable' } }))
  view.ready.resolve()
  await view.guard({ path: '/crm', fullPath: '/crm' })
  expect(view.navigateTo).not.toHaveBeenCalled()
  expect(view.checked.value).toBeNull()
  expect(view.canReachPath).toHaveBeenCalledWith({ id: 1, commercial: { mode: 'saas' } }, '/crm')
})

it('a trial that became ready while the founder was away opens the setup wizard for the home page', async () => {
  const view = loadGuard(false, false, false, true)
  view.trialActivation.mockResolvedValueOnce({ state: 'ready' })
  view.readyDestination.mockResolvedValueOnce('/setup')
  view.ready.resolve()
  await view.guard({ path: '/', fullPath: '/' })
  expect(view.readyDestination).toHaveBeenCalledWith({ id: 1, commercial: { mode: 'saas' } }, '/')
  expect(view.navigateTo).toHaveBeenCalledWith('/setup', { replace: true })
  // Settled before leaving, so the setup page itself is not checked (and redirected) again.
  expect(view.checked.value).toBe(1)
})

it('a ready trial whose home-page destination is the home page itself lets the navigation through', async () => {
  const view = loadGuard(false, false, false, true)
  view.trialActivation.mockResolvedValueOnce({ state: 'ready' })
  view.ready.resolve()
  await view.guard({ path: '/', fullPath: '/' })
  expect(view.navigateTo).not.toHaveBeenCalled()
  expect(view.canReachPath).toHaveBeenCalledWith({ id: 1, commercial: { mode: 'saas' } }, '/')
  expect(view.checked.value).toBe(1)
})

it('a ready trial opening a deep link opens it as it is, with no setup wizard and no fallback app', async () => {
  const view = loadGuard(false, false, false, true)
  view.trialActivation.mockResolvedValueOnce({ state: 'ready' })
  view.ready.resolve()
  await view.guard({ path: '/crm', fullPath: '/crm?view=board' })
  // The wizard does not take a page the founder chose, and no fallback app replaces it either.
  expect(view.readyDestination).not.toHaveBeenCalled()
  expect(view.navigateTo).not.toHaveBeenCalled()
  expect(view.canReachPath).toHaveBeenCalledWith({ id: 1, commercial: { mode: 'saas' } }, '/crm')
  // Settled here, so the deep link of this session is not redirected later either.
  expect(view.checked.value).toBe(1)
  await view.guard({ path: '/', fullPath: '/' })
  expect(view.trialActivation).toHaveBeenCalledTimes(1)
  expect(view.readyDestination).not.toHaveBeenCalled()
  expect(view.navigateTo).not.toHaveBeenCalled()
})

it('a ready trial opening a long or unknown address opens it as it is, never a fallback app', async () => {
  const view = loadGuard(false, false, false, true)
  view.trialActivation.mockResolvedValue({ state: 'ready' })
  view.ready.resolve()
  for (const path of [`/${'x'.repeat(599)}`, '/does/not/exist']) await view.guard({ path, fullPath: path })
  expect(view.readyDestination).not.toHaveBeenCalled()
  expect(view.navigateTo).not.toHaveBeenCalled()
  expect(view.checked.value).toBe(1)
})

it('a ready trial opening a page the identity may not open answers the guard 403, not a fallback app', async () => {
  const view = loadGuard(false, false, false, true)
  view.trialActivation.mockResolvedValueOnce({ state: 'ready' })
  view.canReachPath.mockReturnValue(false)
  view.ready.resolve()
  await expect(view.guard({ path: '/crm', fullPath: '/crm' })).rejects.toMatchObject({ statusCode: 403 })
  expect(view.readyDestination).not.toHaveBeenCalled()
  expect(view.navigateTo).not.toHaveBeenCalled()
})

it('a workspace with nothing to activate applies no readiness destination', async () => {
  const view = loadGuard(false, false, false, true)
  view.trialActivation.mockResolvedValueOnce({ state: 'not_required' })
  view.ready.resolve()
  await view.guard({ path: '/crm', fullPath: '/crm' })
  expect(view.readyDestination).not.toHaveBeenCalled()
  expect(view.navigateTo).not.toHaveBeenCalled()
  expect(view.checked.value).toBe(1)
})

it('a 403 from the trial read keeps the navigation and the check open, unlike a 404', async () => {
  const view = loadGuard(false, false, false, true)
  view.trialActivation.mockRejectedValueOnce(Object.assign(new Error('forbidden'), { statusCode: 403, data: { code: 'forbidden' } }))
  view.ready.resolve()
  await view.guard({ path: '/crm', fullPath: '/crm' })
  expect(view.navigateTo).not.toHaveBeenCalled()
  expect(view.checked.value).toBeNull()
})

it('asks for the trial check owner on every navigation, so the composable can reuse one cookie per app', async () => {
  const view = loadGuard(false, false, false, true)
  view.ready.resolve()
  view.trialActivation.mockResolvedValue({ state: 'not_required' })
  await view.guard({ path: '/crm', fullPath: '/crm' })
  await view.guard({ path: '/inbox', fullPath: '/inbox' })
  // Settled once: the second navigation reads the owner but never asks the control plane again.
  expect(view.trialActivation).toHaveBeenCalledTimes(1)
  expect(view.checked.value).toBe(1)
})

function failedMe(statusCode?: number, code?: string) {
  return { ...(statusCode ? { statusCode } : {}), ...(code ? { data: { code } } : {}) }
}

it('retries a transient identity failure once and continues when the second answer succeeds', async () => {
  const view = loadGuard(false, false, false, false, failedMe(503, 'session_validation_unavailable'))
  view.me.value = null
  view.refresh.mockImplementation(async () => { view.error.value = null; view.me.value = { id: 2 } })
  view.notification.resolve()
  view.ready.resolve()
  await view.guard({ path: '/hr', fullPath: '/hr' })
  expect(view.refresh).toHaveBeenCalledTimes(1)
  expect(view.canReachPath).toHaveBeenCalledWith({ id: 2 }, '/hr')
})

it.each([[503, 'session_validation_unavailable'], [504, undefined], [429, 'session_admission_busy']] as const)(
  'throws the original %s after the second transient failure, never a blanket 502',
  async (statusCode, code) => {
    const view = loadGuard(false, false, false, false, failedMe(statusCode, code))
    view.me.value = null
    view.notification.resolve()
    view.ready.resolve()
    await expect(view.guard({ path: '/hr', fullPath: '/hr' })).rejects.toMatchObject({
      statusCode, fatal: true, ...(code ? { data: { code } } : {}),
    })
    expect(view.refresh).toHaveBeenCalledTimes(1)
  },
)

it('retries a failure with no status (network or timeout) once and falls back to 502 only then', async () => {
  const view = loadGuard(false, false, false, false, failedMe())
  view.me.value = null
  view.notification.resolve()
  view.ready.resolve()
  await expect(view.guard({ path: '/hr', fullPath: '/hr' })).rejects.toMatchObject({ statusCode: 502, fatal: true })
  expect(view.refresh).toHaveBeenCalledTimes(1)
})

it('does not retry a 500 and keeps its status', async () => {
  const view = loadGuard(false, false, false, false, failedMe(500))
  view.me.value = null
  view.notification.resolve()
  view.ready.resolve()
  await expect(view.guard({ path: '/hr', fullPath: '/hr' })).rejects.toMatchObject({ statusCode: 500, fatal: true })
  expect(view.refresh).not.toHaveBeenCalled()
})

it('leaves a 401 untouched: no retry, no fatal error, back to the login page', async () => {
  const view = loadGuard(false, false, false, false, failedMe(401))
  view.me.value = null
  view.notification.resolve()
  view.ready.resolve()
  await view.guard({ path: '/hr', fullPath: '/hr' })
  expect(view.refresh).not.toHaveBeenCalled()
  expect(view.navigateTo).toHaveBeenCalledWith({ path: '/login', query: { next: '/hr' } })
})

async function wrappedFetchFailure(fetchImpl: typeof fetch, timeout?: number) {
  const run = createFetch({ fetch: fetchImpl })
  try {
    await run('/api/v1/me', { retry: 0, ...(timeout ? { timeout } : {}) })
  } catch (raw) {
    return createH3Error(raw as Error)
  }
  throw new Error('expected fetch to fail')
}

it('retries an H3Error-wrapped network or timeout FetchError (default statusCode 500) once and falls back to 502', async () => {
  const networkError = await wrappedFetchFailure(async () => { throw new TypeError('Failed to fetch') })
  expect(networkError.statusCode).toBe(500)

  const timeoutError = await wrappedFetchFailure(
    async (_input, init) => new Promise((_, reject) => {
      init?.signal?.addEventListener('abort', () => reject(init.signal?.reason))
    }),
    10,
  )
  expect(timeoutError.statusCode).toBe(500)

  const bareFetchError = createH3Error(new FetchError('[GET] "/api/v1/me": <no response>'))
  expect(bareFetchError.statusCode).toBe(500)

  for (const wrapped of [networkError, timeoutError, bareFetchError]) {
    const view = loadGuard(false, false, false, false, wrapped)
    view.me.value = null
    view.notification.resolve()
    view.ready.resolve()
    await expect(view.guard({ path: '/hr', fullPath: '/hr' })).rejects.toMatchObject({ statusCode: 502, fatal: true })
    expect(view.refresh).toHaveBeenCalledTimes(1)
  }

  const recovered = loadGuard(false, false, false, false, networkError)
  recovered.me.value = null
  recovered.refresh.mockImplementation(async () => { recovered.error.value = null; recovered.me.value = { id: 2 } })
  recovered.notification.resolve()
  recovered.ready.resolve()
  await recovered.guard({ path: '/hr', fullPath: '/hr' })
  expect(recovered.refresh).toHaveBeenCalledTimes(1)
  expect(recovered.canReachPath).toHaveBeenCalledWith({ id: 2 }, '/hr')
})

it('does not retry an H3Error-wrapped real HTTP 500 FetchError (with or without body) and preserves 500', async () => {
  const json500 = await wrappedFetchFailure(async () => new Response(
    JSON.stringify({ statusCode: 500, data: { code: 'internal_error' } }),
    { status: 500, statusText: 'Internal Server Error', headers: { 'content-type': 'application/json' } },
  ))
  const empty500 = await wrappedFetchFailure(async () => new Response(null, { status: 500, statusText: '' }))

  const viewJson = loadGuard(false, false, false, false, json500)
  viewJson.me.value = null
  viewJson.notification.resolve()
  viewJson.ready.resolve()
  await expect(viewJson.guard({ path: '/hr', fullPath: '/hr' })).rejects.toMatchObject({
    statusCode: 500,
    data: { code: 'internal_error' },
    fatal: true,
  })
  expect(viewJson.refresh).not.toHaveBeenCalled()

  const viewEmpty = loadGuard(false, false, false, false, empty500)
  viewEmpty.me.value = null
  viewEmpty.notification.resolve()
  viewEmpty.ready.resolve()
  await expect(viewEmpty.guard({ path: '/hr', fullPath: '/hr' })).rejects.toMatchObject({ statusCode: 500, fatal: true })
  expect(viewEmpty.refresh).not.toHaveBeenCalled()
})

it('does not retry a 502 schema validation error and throws 502 with errors.badPayload', async () => {
  const zodError = MeSchema.safeParse({ id: 2, lang: null }).error!
  const schemaError = createH3Error({ statusCode: 502, statusMessage: 'invalid_response', cause: zodError })
  expect(isSchemaError(schemaError)).toBe(true)

  const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {})
  try {
    const view = loadGuard(false, false, false, false, schemaError)
    view.me.value = null
    view.notification.resolve()
    view.ready.resolve()
    await expect(view.guard({ path: '/hr', fullPath: '/hr' })).rejects.toMatchObject({
      statusCode: 502,
      statusMessage: 'errors.badPayload',
      fatal: true,
    })
    expect(view.refresh).not.toHaveBeenCalled()
  } finally {
    consoleError.mockRestore()
  }
})
