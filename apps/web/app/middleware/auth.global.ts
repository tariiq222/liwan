import { appRootFallback, canReachPath, demoPageRestricted, planDenialCode, postLoginPath } from '@/utils/accessPolicy'
import { sessionEndLocation } from '@/utils/tenantSuspension'
import { answeredStatus, sessionEndReasonOfError } from '@/composables/useMe'
import { useDemoHost, useDemoSiteUrls } from '@/composables/useDemoSiteUrls'
type ErrorShape = { data?: { code?: unknown, data?: { code?: unknown } } } | null | undefined
const errorCode = (error: unknown) => (error as ErrorShape)?.data?.code ?? (error as ErrorShape)?.data?.data?.code
// A cold upstream or a short overload answers 429/502/503/504, or nothing at all (network failure, timeout): worth one more ask.
const isTransientMeError = (error: unknown) => [undefined, 429, 502, 503, 504].includes(answeredStatus(error))
export default defineNuxtRouteMiddleware(async (to) => {
  // A public page needs no identity at all, so it must not depend on /api/v1/me answering.
  if (to.meta?.access === 'public') return
  const nuxtApp = useNuxtApp()
  const { $i18n } = nuxtApp
  const { me, error, ready, refresh } = useMe()
  const demoSite = useDemoSiteUrls()
  const demoHost = useDemoHost()
  // List debounce writers must pause before the awaited identity refresh can
  // leave an outgoing navigation pending. This notification never grants access.
  if (import.meta.client) await nuxtApp.callHook('liwan:navigation:start', to)
  await ready
  if (import.meta.client && me.value && !(nuxtApp.isHydrating && nuxtApp.payload.serverRendered)) await refresh()
  if (error.value && !isLoggedOutError(error.value) && !isSchemaError(error.value) && isTransientMeError(error.value)) await refresh()
  if (error.value && !isLoggedOutError(error.value)) {
    // A dropped demo host redirects off-site, which a page's own request cannot follow: the address itself is loaded.
    if (import.meta.client && demoHost.value && answeredStatus(error.value) === undefined) return navigateTo(to.fullPath, { external: true })
    if (isSchemaError(error.value)) {
      console.error('[liwan] /api/v1/me failed schema validation', error.value)
      throw createError({ statusCode: 502, statusMessage: $i18n.t('errors.badPayload'), fatal: true })
    }
    // The failure keeps its own status and code, so the error page names what the upstream actually answered.
    const code = errorCode(error.value)
    throw createError({ statusCode: answeredStatus(error.value) ?? 502, statusMessage: $i18n.t('errors.serverUnreachable'), ...(typeof code === 'string' ? { data: { code } } : {}), fatal: true })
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
    throw createError({ statusCode: 403, statusMessage: $i18n.t('errors.forbidden'), data: { code: demoPageRestricted(me.value, to.path) ? 'demo_action_disabled' : planDenialCode(me.value, to.path) ?? 'forbidden' } })
  }
})
