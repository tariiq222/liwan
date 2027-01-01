import { createError, getHeader, setResponseHeader, type H3Event } from 'h3'
import { createKeyedBudget } from './apiSessionBudget'
import { isDemoTarget } from './tenantHostResolver'
import { canonicalApiPath } from './apiPath'
import { uiLocaleHeaders, UI_LOCALE_HEADER } from './uiLocale'
import ar from '../../i18n/locales/ar/common.json'
import en from '../../i18n/locales/en/common.json'

/** Small business-record JSON only; file uploads are unavailable in disposable demos. */
export const MAX_DEMO_BODY = 256 * 1024

type Refusal = 'administration' | 'identity' | 'external' | 'transfer' | 'sharing' | 'upload'
// Ordinary server starts allocate no demo state. Verified demo work shares one process-local set across requests.
function createDemoBudgets() {
  return {
    refusal: createKeyedBudget({ capacity: 10, refillPerSecond: 1 / 6, maxKeys: 5000 }),
    audit: createKeyedBudget({ capacity: 1, refillPerSecond: 1 / 60, maxKeys: 5000 }),
    mutation: createKeyedBudget({ capacity: 60, refillPerSecond: 1, maxKeys: 5000 }),
  }
}
let budgets: ReturnType<typeof createDemoBudgets> | undefined
function demoBudgets() { return budgets ??= createDemoBudgets() }

type DemoBinding = { host?: string; tenantId?: string; database?: string; filestore?: string }

/** `tenant-boundary` owns this context. Never use a request header or the hostname alone as authority. */
export function isDemoRequest(event: H3Event): boolean {
  return isDemoTarget((event.context?.tenant ?? {}) as DemoBinding)
}

function refuse(event: H3Event, tenant: DemoBinding, category: Refusal): never {
  const code = category === 'upload' ? 'demo_upload_disabled' : 'demo_action_disabled'
  const messages = uiLocaleHeaders(event)[UI_LOCALE_HEADER] === 'en' ? en : ar
  // No path, query, body, user identity or credentials enter this event.
  if (demoBudgets().audit.charge(`${tenant.tenantId}:${category}`)) console.warn('[liwan.demo.refused]', { category, tenantId: tenant.tenantId })
  setResponseHeader(event, 'connection', 'close')
  if (!demoBudgets().refusal.charge(tenant.tenantId!)) rateLimited(event)
  throw createError({ statusCode: 403, data: { code, message: messages.errors.codes[code] } })
}

function rateLimited(event: H3Event): never {
  const messages = uiLocaleHeaders(event)[UI_LOCALE_HEADER] === 'en' ? en : ar
  setResponseHeader(event, 'retry-after', 6)
  setResponseHeader(event, 'connection', 'close')
  throw createError({ statusCode: 429, data: { code: 'rate_limited', message: messages.errors.api.rateLimited } })
}

/** Covers BFF entry points before a body is read. App-specific authorization remains in the owning Odoo addon. */
export function assertDemoRequestAllowed(event: H3Event, tenant: DemoBinding | null): void {
  if (!tenant || !isDemoTarget(tenant)) return
  const raw = event.path.split('?', 1)[0]!
  // Inspect only the ASCII namespace first: ordinary UI/asset URLs never go through API normalization.
  const first = raw.replace(/^\/+/, '').split('/', 1)[0]!
    .replace(/%([0-9a-f]{2})/gi, (_escape, hex: string) => String.fromCharCode(Number.parseInt(hex, 16)))
  const namespace = first.replace(/^\/+/, '').split('/', 1)[0]!.toLowerCase()
  if (!['api', 'payment'].includes(namespace)) return
  // Nuxt's BFF router decodes unreserved characters too. Reject ambiguous spellings instead of classifying a different path.
  const path = raw.startsWith('/api/v1/') ? canonicalApiPath(raw) : canonicalApiPath(`/api/v1${raw}`).slice('/api/v1'.length)
  const classified = path.toLowerCase()
  const write = !['GET', 'HEAD', 'OPTIONS'].includes(event.method)
  if ((classified === '/api/auth/logout' && event.method === 'POST') || (classified === '/api/commercial/csrf' && event.method === 'GET') || /^\/api\/commercial\/demo\/(?:enter|quote)$/.test(classified)) return
  if (/^\/(?:api\/commercial|api\/invitations|payment)(?:\/|$)/.test(classified)) refuse(event, tenant, 'administration')
  if (classified === '/api/feedback' && write) refuse(event, tenant, 'external')
  if (/^\/api\/ai\/config(?:\/|$)/.test(classified)) refuse(event, tenant, 'administration')
  if (/^\/api\/(?:v1\/)?admin(?:\/|$)/.test(classified)) refuse(event, tenant, 'administration')
  if (/\/hooks(?:\/|$)/.test(classified)) refuse(event, tenant, 'external')
  if (/^\/api\/v1\/(?:public|integration)(?:\/|$)/.test(classified) || ((write || /\/oauth(?:\/|$)/.test(classified)) && /^\/api\/v1\/integrations(?:\/|$)/.test(classified))) refuse(event, tenant, 'external')
  if (/^\/api\/(?:v1\/)?me\/(?:password|mobile|devices|profile)(?:\/|$)/.test(classified)) refuse(event, tenant, 'identity')
  if (/^\/api\/(?:v1\/)?me(?:\/|$)/.test(classified) && write && !(
    (classified === '/api/v1/me/company' && event.method === 'POST') ||
    (classified === '/api/v1/me/appearance' && event.method === 'PATCH')
  )) refuse(event, tenant, 'identity')
  if (/^\/api\/(?:v1\/)?auth\/(?:code|device)$/.test(classified) && (classified.endsWith('/code') || event.method === 'DELETE')) refuse(event, tenant, 'identity')
  if (/\/(?:imports?|exports?(?:\.[a-z]+)?|bulk|backups?|tenant-export|bank-file|wps-file)(?:\/|$)/.test(classified)) refuse(event, tenant, 'transfer')
  if (/\/(?:share|shares|sharing|share-links?|public-links?|keys?|key-scopes|sites|site-components|secrets|credentials)(?:\/|$)/.test(classified)) refuse(event, tenant, 'sharing')
  if (write && /\/(?:settings|configuration|config)(?:\/|$)/.test(classified)) refuse(event, tenant, 'administration')
  if (write && ((event.method === 'POST' && classified.endsWith('/files')) || /\/(?:attachments?|uploads?|media|avatar|logo)(?:\/|$)/.test(classified) ||
    (getHeader(event, 'content-type') && getHeader(event, 'content-type')!.split(';', 1)[0]!.trim().toLowerCase() !== 'application/json'))) refuse(event, tenant, 'upload')
  if (write && !demoBudgets().mutation.charge(tenant.tenantId!)) rateLimited(event)
}
