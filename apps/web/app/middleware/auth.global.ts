import { appRootFallback, canReachPath, planDenialCode, postLoginPath } from '@/utils/accessPolicy'
import { sessionEndLocation } from '@/utils/tenantSuspension'
import { sessionEndReasonOfError } from '@/composables/useMe'
import { useDemoSiteUrls } from '@/composables/useDemoSiteUrls'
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
  const demoSite = useDemoSiteUrls()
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
  if (to.meta?.access === 'guest') {
    if (me.value) return navigateTo(postLoginPath(me.value, to.query?.next))
    return
  }
  const ended = sessionEndReasonOfError(error.value)
  if (!me.value && ended) {
    const location = sessionEndLocation(ended, demoSite.value.expiredUrl)
    return typeof location === 'string' ? navigateTo(location, { external: true, replace: true }) : navigateTo(location)
  }
  if (!me.value) return navigateTo({ path: '/login', query: to.fullPath === '/' ? {} : { next: to.fullPath } })
  const fallback = appRootFallback(me.value, to.path)
  if (fallback) return navigateTo(fallback, { replace: true })
  if (!canReachPath(me.value, to.path)) {
    // A page closed by the plan says so; only a missing permission asks the user to talk to their administrator.
    throw createError({ statusCode: 403, statusMessage: $i18n.t('errors.forbidden'), data: { code: planDenialCode(me.value, to.path) ?? 'forbidden' } })
  }
})
