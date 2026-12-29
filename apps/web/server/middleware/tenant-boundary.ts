import { assertDemoRequestAllowed } from '../utils/demoRequestPolicy'
import { releaseProbeRequest } from '../utils/releaseReadiness'
import { tenantRequest } from '../utils/tenantRequest'
import { installReleaseContext } from '../utils/releaseRequest'
import { isDemoHostPath, isFindWorkspacePage, isProspectLogin, isProspectRequest } from '../utils/prospectHost'
import { isDemoHost, isDemoTarget } from '../utils/tenantHostResolver'
import { createError, getHeader, getRequestURL, sendRedirect } from 'h3'

// Applies to SSR as well as BFF routes; direct network access must still be denied.
export default defineEventHandler((event) => {
  // Build-owned translation dictionaries contain public UI strings only. This
  // also lets Nitro prerender the hashed files into the immutable release store.
  if (['GET', 'HEAD'].includes(event.method) && /^\/_i18n\/[a-f0-9]{8,64}\/(?:ar|en)\/messages\.json$/.test(event.path)) return
  if (releaseProbeRequest(event)) return
  const pathname = getRequestURL(event).pathname
  if (isProspectRequest({ host: getHeader(event, 'host'), method: event.method, proxyToken: getHeader(event, 'x-liwan-proxy-token'), pathname }, useRuntimeConfig(event))) {
    event.context.tenant = null
    // The common host has no sign-in of its own: a visitor who lands on /login there is sent to the page that finds their workspace.
    if (isProspectLogin(pathname)) return sendRedirect(event, '/find-workspace', 302)
    return
  }
  if (isFindWorkspacePage(pathname)) throw createError({ statusCode: 404 })
  const demoOnly = isDemoHostPath(pathname)
  if (demoOnly && !isDemoHost(getHeader(event, 'host'))) throw createError({ statusCode: 404 })
  const tenant = event.context.tenant = tenantRequest(event)
  // The host's shape is not enough: a dedicated deployment, or a tenant under such a name, is no demo workspace.
  if (demoOnly && !(tenant && isDemoTarget(tenant))) throw createError({ statusCode: 404 })
  assertDemoRequestAllowed(event, tenant)
  installReleaseContext(event)
})
