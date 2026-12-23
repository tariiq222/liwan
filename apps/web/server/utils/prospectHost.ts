import { timingSafeEqual } from 'node:crypto'
import { ERROR_REPORT_PATH } from '../../shared/utils/errorReportScrub'

type ProspectConfig = { customerCommercialEnabled?: boolean | string; customerCommercialPublicOrigin?: string }

/** The marketing site's public route: the contact form. Served on the common host whenever the commercial integration is on. */
export const PUBLIC_SITE_API = /^\/api\/commercial\/public\/contact$/
/** "Find my workspace": the page, its relay and the widget settings it reads. They live on the common host only. */
export const FIND_WORKSPACE_API = /^\/api\/invitations\/find-workspace$/
export const HUMAN_CHECK_API = /^\/api\/commercial\/public\/human-check$/
export const isFindWorkspacePage = (pathname: string) => /^\/find-workspace\/?$/.test(pathname)
/** The common host serves no sign-in: `/login` there leads to the find page (tenant hosts keep their own `/login`). */
export const isProspectLogin = (pathname: string) => /^\/login\/?$/.test(pathname)
/** The browser reporter's tunnel: the public pages report through it too, and it needs no tenant (its events carry no tenant tag there). */
const isErrorReportPost = (request: { method?: string; pathname: string }) => request.method === 'POST' && request.pathname === ERROR_REPORT_PATH
/** The marketing site's demo form: the public demo calls, made cross-origin (so with a CORS preflight), on the common host only. */
const PUBLIC_DEMO_API = /^\/api\/commercial\/demo\/(?:start|resend|verify|status)$/
const isPublicDemoCall = (request: { method?: string; pathname: string }) => ['POST', 'OPTIONS'].includes(request.method ?? '') && PUBLIC_DEMO_API.test(request.pathname)
/** The pages and calls that exist inside a demo workspace only, in any spelling a router may still match. */
const DEMO_HOST_PATH = /^\/+(?:api\/+commercial\/+)?demo\/+(?:enter|quote)\/*$/i
export function isDemoHostPath(pathname: string): boolean {
  try { return DEMO_HOST_PATH.test(decodeURIComponent(pathname)) } catch { return false }
}
const PROSPECT_PATHS = [/^\/payment-done\/?$/, /^\/api\/commercial\/payment-callback$/, /^\/_nuxt\//, PUBLIC_SITE_API, FIND_WORKSPACE_API, HUMAN_CHECK_API]

/** The `x-liwan-tenant` value signed for a payment return that arrives on the LiwanOS public host. */
export const PROSPECT_TENANT = 'public'

/**
 * True for a request to the LiwanOS public host (the configured `customerCommercialPublicOrigin`) in shared mode.
 * That host belongs to no tenant: a customer whose first order is paid there has no workspace yet. It still
 * has to come through the shared proxy (token), and only the paths above are served; everything else on this host
 * goes on to the tenant boundary, which refuses it.
 */
export function isProspectRequest(request: { host?: string; method?: string; proxyToken?: string; pathname: string }, config: ProspectConfig): boolean {
  if ((process.env.LIWAN_TENANCY_MODE ?? 'dedicated') !== 'shared') return false
  if (!(config.customerCommercialEnabled === true || config.customerCommercialEnabled === 'true')) return false
  let host: string
  try { host = new URL(config.customerCommercialPublicOrigin ?? '').host.toLowerCase() } catch { return false }
  if (request.host?.toLowerCase() !== host) return false
  const token = process.env.LIWAN_SHARED_PROXY_TOKEN ?? ''
  const supplied = request.proxyToken ?? ''
  if (token.length < 32 || Buffer.byteLength(token) !== Buffer.byteLength(supplied) || !timingSafeEqual(Buffer.from(token), Buffer.from(supplied))) return false
  if (isFindWorkspacePage(request.pathname) || isProspectLogin(request.pathname)) return true
  if (isErrorReportPost(request) || isPublicDemoCall(request)) return true
  return PROSPECT_PATHS.some(pattern => pattern.test(request.pathname))
}
