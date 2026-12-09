import { appRootFallback, canReachPath, planDenialCode, postLoginPath } from '@/utils/accessPolicy'
type ErrorShape = {
  statusCode?: number
  status?: number
  statusMessage?: string
  statusText?: string
  data?: { code?: unknown, data?: { code?: unknown } }
  cause?: unknown
  response?: { status?: number }
} | null | undefined
const rawStatus = (error: unknown): number | undefined => {
  const e = error as ErrorShape
  const status = e?.statusCode ?? e?.status ?? e?.response?.status
  return typeof status === 'number' ? status : undefined
}
// Nuxt's useAsyncData wraps rejected errors in an H3Error that defaults statusCode to 500 when the
// input had no HTTP status, keeping the FetchError or its underlying network/timeout Error in `cause`.
// A real HTTP 500 carries status 500 / response on `cause` (and/or statusMessage/data); a no-response
// failure carries none of those, so treat its synthesized 500 as no HTTP status.
const errorStatus = (error: unknown): number | undefined => {
  const e = error as ErrorShape
  const status = rawStatus(e)
  if (status === 500 && e?.cause && typeof e.cause === 'object' && e.data === undefined && !e.statusMessage && !e.statusText && rawStatus(e.cause) === undefined) return undefined
  return status
}
const errorCode = (error: unknown) => (error as ErrorShape)?.data?.code ?? (error as ErrorShape)?.data?.data?.code
// A cold upstream or a short overload answers 429/502/503/504, or nothing at all (network failure, timeout): worth one more ask.
const isTransientMeError = (error: unknown) => [undefined, 429, 502, 503, 504].includes(errorStatus(error))
export default defineNuxtRouteMiddleware(async (to) => {
  // A public page needs no identity at all, so it must not depend on /api/v1/me answering.
  if (to.meta?.access === 'public') return
  const nuxtApp = useNuxtApp()
  const { $i18n } = nuxtApp
  const { me, error, ready, refresh } = useMe()
  // List debounce writers must pause before the awaited identity refresh can
  // leave an outgoing navigation pending. This notification never grants access.
  if (import.meta.client) await nuxtApp.callHook('liwan:navigation:start', to)
  await ready
  if (import.meta.client && me.value && !(nuxtApp.isHydrating && nuxtApp.payload.serverRendered)) await refresh()
  if (error.value && !isLoggedOutError(error.value) && !isSchemaError(error.value) && isTransientMeError(error.value)) await refresh()
  if (error.value && !isLoggedOutError(error.value)) {
    if (isSchemaError(error.value)) {
      console.error('[liwan] /api/v1/me failed schema validation', error.value)
      throw createError({ statusCode: 502, statusMessage: $i18n.t('errors.badPayload'), fatal: true })
    }
    // The failure keeps its own status and code, so the error page names what the upstream actually answered.
    const code = errorCode(error.value)
    throw createError({ statusCode: errorStatus(error.value) ?? 502, statusMessage: $i18n.t('errors.serverUnreachable'), ...(typeof code === 'string' ? { data: { code } } : {}), fatal: true })
  }
  // No identity carries no settled trial check. This runs before the guest pages return, so the sign-in page a
  // signed-out or expired session lands on opens the check again for whoever signs in next.
  if (!me.value) useTrialActivationChecked().value = null
  if (to.meta?.access === 'guest') {
    if (me.value) return navigateTo(postLoginPath(me.value, to.query?.next))
    return
  }
  if (!me.value && isTenantSuspendedError(error.value)) return navigateTo({ path: '/login', query: { reason: 'tenant_suspended' } })
  if (!me.value) return navigateTo({ path: '/login', query: to.fullPath === '/' ? {} : { next: to.fullPath } })
  if (to.path !== '/subscription/activate' && !me.value.mobile_required &&
      me.value.commercial?.mode === 'saas' && useRuntimeConfig().public.customerCommercialEnabled &&
      useCustomerCapabilities().can('subscription.manage')) {
    const checked = useTrialActivationChecked()
    if (checked.value !== me.value.id) {
      const identity = me.value.id
      // A workspace the vendor onboarded has no commercial customer record, so `trial/activation` answers 404 for it:
      // that is nothing to activate, not a failure, and must not send the founder there on every new session.
      const notFound = (cause: unknown) => ((cause as { statusCode?: number } | null)?.statusCode ?? (cause as { status?: number } | null)?.status) === 404
      const status = await useSubscriptionApi().trialActivation().catch((cause: unknown) => (notFound(cause) ? { state: 'not_required' as const } : null))
      // Any other failure (the control plane is down, or answers 503 `commercial_unavailable`) is not a state: sending
      // the founder to the activation page there would fire a POST `trial/activation` on a guess. The navigation goes
      // through and the identity stays unchecked, so every navigation asks again until an answer settles it.
      const state = status?.state ?? null
      // `next` keeps the deep link: the activation page returns there, so a founder who was already activated does not
      // land on the home page after one slow read.
      if (state === 'waiting' || state === 'applying' || state === 'failed') {
        return navigateTo({ path: '/subscription/activate', query: { next: to.fullPath } }, { replace: true })
      }
      if (state === 'ready' || state === 'not_required') checked.value = identity
      // A trial that became ready while the founder was away (the tab closed during activation) opens the setup wizard
      // only for the home page, the one entry the founder did not choose. Any other target — a deep link, an unknown
      // path, a page the identity may not open — opens as it is, its own page, 404 or 403: never bounced to `/setup`
      // or to a fallback app.
      if (state === 'ready' && to.path === '/') {
        const target = await useTrialReadyDestination()(me.value, to.fullPath)
        if (target !== to.fullPath) return navigateTo(target, { replace: true })
      }
    }
  }
  const fallback = appRootFallback(me.value, to.path)
  if (fallback) return navigateTo(fallback, { replace: true })
  if (!canReachPath(me.value, to.path)) {
    // A page closed by the plan says so; only a missing permission asks the user to talk to their administrator.
    throw createError({ statusCode: 403, statusMessage: $i18n.t('errors.forbidden'), data: { code: planDenialCode(me.value, to.path) ?? 'forbidden' } })
  }
})
