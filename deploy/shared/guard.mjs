import { isIP } from 'node:net'
import http from 'node:http'
import { createBodyAdmission, destroyUpstreamWhenCallerCloses, readBodyBytes } from '../../apps/web/server/utils/bufferAdmission.mjs'
import { isReleaseAssetRequest, readAsset, validateAssetStore } from '../../apps/web/server/utils/releaseAssets.ts'
import { createHmac, timingSafeEqual } from 'node:crypto'
import { readTenantRegistry, validateRegistry } from '../../apps/web/server/utils/tenantRegistry.ts'
import { BEARER_KEY, isServiceAuthorizedRequest } from '../../apps/web/server/utils/serviceAuthorization.ts'
import { isDemoHost, isDemoTarget, isRestoreHost, resolveTenantHost } from '../../apps/web/server/utils/tenantHostResolver.ts'
import { isReleaseContinuation, orderedReleaseLeases, readReleasePools, readReleaseRoute, selectReleaseRoute } from '../../apps/web/server/utils/releaseRouting.ts'
import { closeSync, constants, existsSync, fstatSync, lstatSync, openSync, readdirSync, readFileSync, readSync } from 'node:fs'
import { join } from 'node:path'
import { pipeline } from 'node:stream/promises'
import { applyDocumentHeaders } from './securityHeaders.mjs'

// The visitor's address. It is trusted because the edge derives it from the connection and writes it on every request (deploy/stack/Caddyfile):
// a client's own copy is refused there, and here anything but one plain address is. The web server gets it on every hop, to key its budgets
// and to sign it for the control plane; Odoo gets it on the integration namespace and the trusted hop's sign-in alone, and the common host on the routes that take one.
const CLIENT_ADDRESS_HEADER = 'x-liwan-client-ip'
/** One plain IP address. Node joins repeated header lines with a comma, so two copies never pass; an IPv6 zone is free text of any length. */
const isVisitorAddress = value => typeof value === 'string' && isIP(value) !== 0 && !value.includes('%')
const paymentCallbackApi = '/api/commercial/payment-callback'
const demoEnterApi = '/api/commercial/demo/enter'
const demoQuoteApi = '/api/commercial/demo/quote'
// The integration namespace (singular; `/api/v1/integrations/` is the session settings API). Its callers are servers and browsers on
// other origins holding a publishable key: they send `Authorization: Bearer <key>` and no cookie, and the edge sets the visitor address.
const INTEGRATION_PREFIX = '/api/v1/integration/'
const integrationBearer = /^Bearer [A-Za-z0-9._~+/=-]{16,512}$/
/** Whether the RAW request target (never a normalised one) is a well-formed integration API route: the exact, case-sensitive prefix
 * and at least one more character, no `%`, `//` or `.`/`..` segment in the path, and no backslash, `#`, control or non-ASCII
 * character anywhere. Only such a request keeps its bearer key; the query string may carry `%`. */
export function isIntegrationApiRequest(rawUrl) {
  if (typeof rawUrl !== 'string' || !rawUrl.startsWith(INTEGRATION_PREFIX) || /[\\#]|[^\x21-\x7e]/.test(rawUrl)) return false
  const path = rawUrl.split('?')[0]
  return path.length > INTEGRATION_PREFIX.length && !/%|\/\//.test(path) && !path.split('/').some(segment => segment === '.' || segment === '..')
}
/** Whether a target names the integration namespace once case, percent-encoding, backslashes, repeated slashes and dot segments are
 * resolved. Such a target that is not strictly well-formed is refused, never forwarded with a key. */
export const resemblesIntegrationApi = rawUrl => resolvedPaths(rawUrl).some(path => path.startsWith(INTEGRATION_PREFIX))
/** The lowercase paths a target may mean to a later hop: as sent and with its dot segments resolved, both decoded and without repeated slashes. */
function resolvedPaths(rawUrl) {
  let normalised = ''
  try { normalised = new URL(rawUrl, 'http://boundary.invalid').pathname } catch { /* the raw form is still checked below */ }
  return [rawUrl.split(/[?#]/)[0], normalised].map(path => path.replace(/%([0-9a-f]{2})/gi, (_, hex) => String.fromCharCode(parseInt(hex, 16)))
    .replace(/\\/g, '/').replace(/\/{2,}/g, '/').toLowerCase())
}
// The tenant's export file: the one API route a browser reaches on Odoo directly, on its evented port. The file has no size limit, and
// Nuxt would buffer it while an Odoo HTTP worker is killed at its time limit.
const exportDownloadTarget = /^\/api\/v1\/admin\/tenant-export\/[1-9][0-9]{0,9}\/download$/
/** Whether the RAW request target is exactly the export file's route: no query, encoding, dot segment, repeated or trailing slash. */
export const isExportDownloadRequest = rawUrl => typeof rawUrl === 'string' && exportDownloadTarget.test(rawUrl)
/** Whether a target names an export file once its aliases are resolved. Unless it is the exact route it is refused, so none reaches an Odoo worker through Nuxt. */
const resemblesExportDownload = rawUrl => resolvedPaths(rawUrl).some(path => /^\/api\/v1\/admin\/tenant-export\/.*download/s.test(path))
/** One `Authorization` header (a repeated one is dropped, as its joined value never matches) of the bearer shape an integration key has. */
export const isIntegrationBearer = req => typeof req.headers.authorization === 'string' && integrationBearer.test(req.headers.authorization) &&
  (req.rawHeaders ?? []).filter((_, i) => i % 2 === 0 && req.rawHeaders[i].toLowerCase() === 'authorization').length <= 1
const forwardingHeader = /^(forwarded$|x-forwarded-)/i
const SIGN_IN_ROUTE = '/web/session/authenticate'
const SIGN_OUT_ROUTE = '/web/session/destroy'
const SUPPORT_BROWSER_ROUTE = '/api/auth/support/enter'
const SUPPORT_INTERNAL_ROUTE = '/api/v1/auth/support/enter'
const SUPPORT_ENTRY_HEADER = 'x-liwan-support-entry'
const SUPPORT_TOKEN_LIMIT = 2048
const SUPPORT_FORM_LIMIT = 6 + 3 * SUPPORT_TOKEN_LIMIT
const SUPPORT_JSON_LIMIT = SUPPORT_TOKEN_LIMIT + 64
const supportRoute = rawUrl => resolvedPaths(rawUrl).some(path => [SUPPORT_BROWSER_ROUTE, SUPPORT_INTERNAL_ROUTE].some(route => path === route || path.startsWith(`${route}/`)))
const validSupportToken = token => typeof token === 'string' && token.length <= SUPPORT_TOKEN_LIMIT && /^[A-Za-z0-9_-]{1,32}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/.test(token)
const supportSessionPresent = header => (header ?? '').split(';').some(pair => /^(?:__Host-)?session_id$/.test(pair.split('=')[0].replace(/[^\w-]/g, '')))
/** These two fixed schemas reject duplicates and selectors before either hop is dispatched. */
function inspectSupportBody(body, internal) {
  const raw = body.toString('utf8')
  let token
  if (internal) {
    if (!/^\s*\{\s*"token"\s*:\s*"[A-Za-z0-9_.-]+"\s*\}\s*$/.test(raw)) throw Error('invalid_support_body')
    token = JSON.parse(raw).token
  } else {
    const separator = raw.indexOf('=')
    if (separator < 0 || raw.slice(0, separator) !== 'token' || raw.includes('&')) throw Error('invalid_support_body')
    const encodedFormComponent = raw.slice(separator + 1).replace(/\+/g, ' ')
    token = decodeURIComponent(encodedFormComponent)
  }
  if (!validSupportToken(token)) throw Error('invalid_support_body')
}
/** The session routes only the trusted hop may POST to Odoo; no browser reaches them. */
export const ODOO_SESSION_ROUTES = [SIGN_IN_ROUTE, SIGN_OUT_ROUTE]
// `X_Liwan_...` too: a CGI-style reader folds `_` into `-` and would take it for the real header.
export const forbidden = /^(x-odoo-|x-openerp-|x[-_]liwan[-_]|forwarded$|x-forwarded-)/i
// The web's double-submit CSRF token (compared with its cookie, never trusted as identity); Nuxt hop only.
const browserHeaders = new Set(['x-liwan-csrf'])
// The UI language the web proxy forwards on its trusted hop; any other value, or any other sender, is refused.
const UI_LOCALE_HEADER = 'x-liwan-ui-locale'
const uiLocale = value => value === 'ar' || value === 'en'
// Preconditions the fiscal write states about its sign-in user and company; Odoo compares them with the session, they select nothing.
// A plain positive decimal no wider than an exact JavaScript integer, as odoo-addons/liwan_finance/controllers/finance_setup.py requires.
const EXPECTED_ID_HEADERS = new Set(['x-liwan-expected-user-id', 'x-liwan-expected-company-id'])
const expectedId = value => typeof value === 'string' && /^[1-9][0-9]{0,15}$/.test(value) && Number(value) <= Number.MAX_SAFE_INTEGER
// The browser holds the session and device cookies under the `__Host-` prefix (Secure, Path=/, no Domain), which no
// sibling or parent domain can set. The hops behind the guard keep Odoo's own names, so the guard is the one place
// that translates. An unprefixed pair sent by a browser is planted or stale: it is dropped, never read. So is a look-alike
// of either spelling: the cookie parsers of Odoo and Nuxt trim a name (Odoo's a no-break space too) and would read it as the real cookie.
const HOST_PREFIX = '__Host-'
export const sessionCookieName = 'session_id='
const deviceCookieName = 'liwan_device='
const guardedCookie = value => value.startsWith(sessionCookieName) || value.startsWith(deviceCookieName)
const hostCookie = value => value.startsWith(HOST_PREFIX) && guardedCookie(value.slice(HOST_PREFIX.length))
/** Whether a browser's pair may not pass: its name is a guarded one, prefixed or not, once every character outside a plain name is ignored, and is not spelled exactly with the prefix. */
const plantedCookie = value => {
  const canonical = `${value.split('=')[0].replace(/[^\w-]/g, '')}=`
  return !hostCookie(value) && (guardedCookie(canonical) || hostCookie(canonical))
}
// Before a name only the separator's blanks go: `trim()` would also drop a no-break space there and make the name an exact `__Host-` one.
const trimPair = value => value.replace(/^[ \t]+/, '').trimEnd()
/** The cookies one hop receives: a trusted hop's as they are, a browser's with the exact prefixed pairs under Odoo's names and no planted one. */
export function hopCookies(header, internal) {
  const cookies = (header ?? '').split(';').map(trimPair).filter(Boolean)
  if (internal) return cookies
  return cookies.filter(value => !plantedCookie(value))
    .map(value => hostCookie(value) ? value.slice(HOST_PREFIX.length) : value)
}
/** The session pairs among one hop's cookies. More than one is ambiguous: neither guard picks between them. */
export const sessionPairs = cookies => cookies.filter(value => value.startsWith(sessionCookieName))
/** The device pair among one hop's cookies, or null unless there is exactly one and it is well formed. */
export function devicePair(cookies) {
  const devices = cookies.filter(value => value.startsWith(deviceCookieName))
  return devices.length === 1 && deviceToken.test(devices[0].slice(deviceCookieName.length)) ? devices[0] : null
}
/** The cookie header of a hop to Odoo: the session and device pairs alone. Odoo's parser reads a quoted value across `;`, so any other pair could hide them. */
export const odooCookieHeader = (session, device) => [session, device].filter(Boolean).join('; ')
/** One Set-Cookie of a guarded name as a browser must hold it: the `__Host-` name with the attributes that prefix
 * requires and the lifetime the cookie came with. Any other cookie passes unchanged. */
export function hostPrefixedCookie(cookie) {
  const [first, ...attributes] = cookie.split(';').map(part => part.trim())
  if (!guardedCookie(first)) return cookie
  const lifetime = attributes.filter(part => /^(?:max-age|expires)=/i.test(part))
  return [`${HOST_PREFIX}${first}`, 'Path=/', 'HttpOnly', 'Secure', 'SameSite=Lax', ...lifetime].join('; ')
}
// How long a sealed session and its cookie live, in seconds, for every tenant (owner decision 2026-12-31): without use, and from the
// sign-in whatever its use. A demo workspace lasts one day and its visitor enters it once, by a one-time link.
const SESSION_IDLE_TTL = 8 * 60 * 60
const SESSION_ABSOLUTE_TTL = 7 * 24 * 60 * 60
const DEMO_SESSION_TTL = 24 * 60 * 60
/** The second a session sealed at `now` ends. */
const sessionEnd = (tenant, startedAt, now) => isDemoTarget(tenant) ? now + DEMO_SESSION_TTL : Math.min(now + SESSION_IDLE_TTL, startedAt + SESSION_ABSOLUTE_TTL)
const sessionCookie = (prefix, value, maxAge) => `${prefix}${sessionCookieName}${value}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=${maxAge}`
const clearedSessionCookie = prefix => sessionCookie(prefix, '', 0)
const deviceToken = /^[A-Za-z0-9_-]{20,256}$/
const deviceMaxAge = 30 * 24 * 60 * 60
const selectors = /^(db|database|session_id|sid)$/i
const integrationHookPath = /^\/api\/v1\/public\/integrations\/hooks\/[a-z][a-z0-9_]*\/[0-9]+\/[a-z][a-z0-9-]*$/
// Match the BFF's fixed public auth budgets before this edge buffers JSON.
// Separate hop pools avoid a public BFF request deadlocking its internal continuation.
const acquireExternalBody = createBodyAdmission('session')
const acquireInternalBody = createBodyAdmission('session')
// Demo calls are anonymous and their relay may last half a minute: a queue of their own bounds them and never holds a credit a sign-in waits for.
const acquireDemoBody = createBodyAdmission('session')
const publicAuthBodyLimits = { '/api/auth/login': 64 * 1024 }
// Every other public auth body is a code, a channel or a device name (MAX_PUBLIC_MFA_BODY in the BFF).
const PUBLIC_AUTH_BODY_LIMIT = 1024
// Every demo call a visitor makes before or without a session, on the common host and inside a demo workspace: the largest valid form is above 4 KiB.
const DEMO_BODY_LIMIT = 8192
// How often an open websocket's tenant, session and release route are checked again.
const SOCKET_RECHECK_MS = 30_000
const equal = (a, b) => typeof a === 'string' && typeof b === 'string' && Buffer.byteLength(a) === Buffer.byteLength(b) && timingSafeEqual(Buffer.from(a), Buffer.from(b))
/** The keyring from LIWAN_SESSION_KEYS. A parse error is replaced by a fixed message: Node's SyntaxError text quotes a
 * fragment of the input, which is a secret. The strength of each secret is checked by sessionCodec. */
export function parseSessionKeys(raw) {
  let keys
  try { keys = JSON.parse(raw) } catch { keys = undefined }
  if (keys === null || typeof keys !== 'object' || Array.isArray(keys)) throw Error('invalid_session_keys: LIWAN_SESSION_KEYS must be a JSON object mapping key id to a secret, e.g. {"k1":"<32+ random bytes>"}')
  return keys
}
const ENVELOPE_VERSION = 2
const ENVELOPE_FIELDS = 7
/** Seals an Odoo session id for one tenant as a signed `[version, kid, tenantId, registryRevision, startedAt, expiresAt, sid]`. */
export function sessionCodec(keys, activeKid, now = () => Math.floor(Date.now() / 1000)) {
  if (!keys[activeKid] || Object.values(keys).some(k => typeof k !== 'string' || Buffer.byteLength(k) < 32)) throw Error('invalid_session_keyring')
  const mac = (payload, kid) => createHmac('sha256', keys[kid]).update(payload).digest('base64url')
  return {
    /** `startedAt` is the sign-in time of the session this one continues; a sign-in starts now. */
    seal(sid, tenant, startedAt = now()) {
      if (!/^[a-zA-Z0-9_-]{1,256}$/.test(sid)) throw Error('invalid_sid')
      const payload = Buffer.from(JSON.stringify([ENVELOPE_VERSION, activeKid, tenant.tenantId, tenant.registryRevision, startedAt, sessionEnd(tenant, startedAt, now()), sid])).toString('base64url')
      return `${payload}.${mac(payload, activeKid)}`
    },
    /** The session of an envelope with the seconds it has left, or a throw. No envelope may last longer than one sealed now would. */
    open(value, tenant) {
      if (typeof value !== 'string' || value.length > 2048 || !/^[\w-]+\.[\w-]+$/.test(value)) throw Error('invalid_session')
      const [payload, sig] = value.split('.')
      const data = JSON.parse(Buffer.from(payload, 'base64url').toString())
      if (!Array.isArray(data) || data.length !== ENVELOPE_FIELDS) throw Error('invalid_session')
      const [version, kid, tenantId, registryRevision, startedAt, expiresAt, sid] = data
      if (version !== ENVELOPE_VERSION || !Object.hasOwn(keys, kid) || !equal(sig, mac(payload, kid)) || tenantId !== tenant.tenantId || registryRevision !== tenant.registryRevision || !/^[a-zA-Z0-9_-]{1,256}$/.test(sid)) throw Error('invalid_session')
      const time = now()
      if (!Number.isSafeInteger(startedAt) || startedAt > time || !Number.isSafeInteger(expiresAt) || expiresAt <= time || expiresAt > sessionEnd(tenant, startedAt, time)) throw Error('invalid_session')
      return { sid, startedAt, remaining: expiresAt - time }
    },
    /** A new envelope for an open session past half its idle life, or null when it is too early or the absolute limit leaves nothing to add. */
    renew({ sid, startedAt, remaining }, tenant) {
      const time = now()
      if (isDemoTarget(tenant) || remaining >= SESSION_IDLE_TTL / 2 || sessionEnd(tenant, startedAt, time) - time <= remaining) return null
      return this.seal(sid, tenant, startedAt)
    },
  }
}
// Longer than any request that still carries a replaced session can take: 5 minutes to arrive (Node's request timeout), then about 2
// of waiting and 2 of work in the web server (upstreamDeadlines.ts, ai/upstream.ts).
const RETIRED_SESSION_AGE_MS = 15 * 60 * 1000
const RETIRED_SESSIONS_LIMIT = 10_000
/** The Odoo session ids this guard process saw replaced or ended, for a while: a late reply to a request that held one must not renew it.
 * One process is enough, because the stack runs one guard and the web server reaches Odoo through it too. */
export function createRetiredSessions({ limit = RETIRED_SESSIONS_LIMIT, ageMs = RETIRED_SESSION_AGE_MS } = {}) {
  const retiredAt = new Map()
  const has = sid => retiredAt.has(sid) && Date.now() - retiredAt.get(sid) < ageMs
  return {
    has,
    add(sid) {
      // Entries stand in order of age, so the first ones are the expired ones and the next to give way.
      retiredAt.delete(sid)
      for (const oldest of retiredAt.keys()) {
        if (retiredAt.size < limit && has(oldest)) break
        retiredAt.delete(oldest)
      }
      retiredAt.set(sid, Date.now())
    },
  }
}
/**
 * The prospect origin belongs to no tenant. Only the listed public flows and built assets reach Nuxt.
 * Of the visitor address the edge sets on every request, only the routes that take one see it. The guard is on the private network.
 */
// "Find my workspace" (the page, the common host's /login that leads to it, its relay, which needs the visitor address, and the
// widget settings the page reads, which need none).
const findWorkspaceApi = '/api/invitations/find-workspace'
const humanCheckApi = '/api/commercial/public/human-check'
// The marketing site's contact form (CORS preflight included); the form needs the visitor address like find-workspace.
const publicContactApi = '/api/commercial/public/contact'
// The marketing site's demo form (CORS preflights included), addressed like the contact form. Its `status` call names the demo session it
// asks about in a field called `session_id`, the one selector name any body may carry, there alone.
const publicDemoApi = /^\/api\/commercial\/demo\/(?:start|resend|verify|status)$/
const demoStatusApi = '/api/commercial/demo/status'
const prospectRoutes = [
  [/^\/(?:payment-done|find-workspace|login)\/?$/, ['GET', 'HEAD']],
  [/^\/api\/invitations\/find-workspace$/, ['POST']],
  [/^\/api\/commercial\/public\/human-check$/, ['POST']],
  [/^\/api\/commercial\/payment-callback$/, ['GET', 'POST']],
  [/^\/api\/commercial\/public\/contact$/, ['POST', 'OPTIONS']],
  [publicDemoApi, ['POST', 'OPTIONS']],
  [/^\/_nuxt\/[A-Za-z0-9._\-/]+$/, ['GET', 'HEAD']],
  [/^\/(?:fonts\/[A-Za-z0-9-]+\.woff2|favicon\.(?:ico|svg)|email\/(?:mark|sadu-tile)\.png)$/, ['GET', 'HEAD']],
  [/^\/_i18n\/[a-f0-9]{8,64}\/(?:ar|en)\/messages\.json$/, ['GET', 'HEAD']],
]
export function prospectPlan(req, prospectHost, token) {
  if (!prospectHost || req.headers.host?.toLowerCase() !== prospectHost.toLowerCase()) return null
  if (!token || token.length < 32) throw Error('invalid_proxy_token')
  if (!req.url.startsWith('/') || req.url.startsWith('//') || /[\\\r\n]/.test(req.url) || req.url.includes('#')) throw Error('invalid_path')
  const url = new URL(req.url, 'http://boundary.invalid')
  const method = req.method ?? 'GET'
  if (url.pathname.includes('..') || !prospectRoutes.some(([pattern, methods]) => pattern.test(url.pathname) && methods.includes(method))) throw Error('forbidden_route')
  for (const key of url.searchParams.keys()) if (selectors.test(key)) throw Error('forbidden_selector')
  const demo = publicDemoApi.test(url.pathname)
  // A site form's preflight takes no address, its POST does.
  const addressed = url.pathname === findWorkspaceApi || url.pathname === paymentCallbackApi || ((demo || url.pathname === publicContactApi) && method === 'POST')
  const headers = { ...req.headers }
  for (const key of Object.keys(headers)) {
    if (!forbidden.test(key)) continue
    // Forwarding headers are dropped silently (owner decision 2026-12-08: TLS-inspection proxies add them).
    if (forwardingHeader.test(key)) { delete headers[key]; continue }
    // The visitor address is dropped here and set again below on the routes that take one. Any other routing header is a forgery: refused.
    if (!browserHeaders.has(key) && key !== CLIENT_ADDRESS_HEADER) throw Error('forbidden_header')
    delete headers[key]
  }
  if ((demo || url.pathname === humanCheckApi) && url.search) throw Error('forbidden_route')
  if (addressed) {
    const ip = req.headers[CLIENT_ADDRESS_HEADER]
    // The payment return names its attempt in the query; the other addressed routes take none.
    if ((url.search && url.pathname !== paymentCallbackApi) || !isVisitorAddress(ip)) throw Error('forbidden_route')
    headers[CLIENT_ADDRESS_HEADER] = ip
  }
  delete headers.authorization
  // The common host keeps no session: no prospect request carries a cookie.
  delete headers.cookie
  headers['x-liwan-proxy-token'] = token
  return { tenant: null, internal: false, odoo: false, prospect: true, headers, path: url.pathname + url.search, clearSession: false }
}
/**
 * Restore targets live in their own registry file (`LIWAN_RESTORE_REGISTRY_PATH`, written by the control plane's
 * restore publication) and never in the tenant registry: a restored copy must not be able to claim a tenant's
 * database, filestore or host. The file is consulted only for restore hosts (`r<32 hex>.restore.<domain>`), so a
 * missing, malformed or half-published restore file can deny restore hosts and nothing else.
 * - no path configured, or a host outside the restore namespace: no restore targets;
 * - file absent (and no `.pending` barrier): no restore targets, so the restore host is simply unknown;
 * - anything else (barrier present, unreadable, malformed, a non-restore host, or a host, tenant id, database or
 *   filestore also present in the tenant registry): `restore_registry_unavailable`, denied like any boundary refusal.
 * It is read per request, with no cache, so a republished file is seen by the next request.
 */
function readRestoreTargets(restoreRegistryPath, mainTargets) {
  return readSideTargets(restoreRegistryPath, target => isRestoreHost(target.host), () => mainTargets, 'restore_registry_unavailable')
}
/**
 * Demo workspaces live in a third file (`LIWAN_DEMO_REGISTRY_PATH`, written by the control plane's demo worker), under the restore
 * registry's rules: only a demo host (`demo-<12 hex>.<domain>`) that the tenant registry does not name reads it, an absent file means no
 * demos, and anything else that is wrong with it, a target that is not one demo identity or that clashes with a tenant or a restore target
 * included, is `demo_registry_unavailable` for demo hosts alone.
 */
function readDemoTargets(demoRegistryPath, restoreRegistryPath, mainTargets) {
  return readSideTargets(demoRegistryPath, isDemoTarget, () => [...mainTargets, ...readRestoreTargets(restoreRegistryPath, mainTargets)], 'demo_registry_unavailable')
}
// Far above any real side registry; a larger file is refused before a byte of it is read.
const SIDE_REGISTRY_LIMIT = 1 << 20
/**
 * A side registry read like `readTenantRegistry` (the `.pending` barrier before and after, the same validation), from a directory the
 * control plane's worker may write. The read is synchronous and every tenant shares this process, so what is opened is checked first:
 * `O_NONBLOCK` keeps a FIFO from blocking the open, and only a regular file under the limit, never a link, is read, up to its size.
 */
function readSideRegistry(path) {
  const requirePublished = () => {
    if (lstatSync(`${path}.pending`, { throwIfNoEntry: false })) throw Error('side_registry_pending')
  }
  requirePublished()
  const file = openSync(path, constants.O_RDONLY | constants.O_NONBLOCK | constants.O_NOFOLLOW)
  let raw
  try {
    const info = fstatSync(file)
    if (!info.isFile() || info.size > SIDE_REGISTRY_LIMIT) throw Error('side_registry_invalid')
    raw = Buffer.alloc(info.size)
    let filled = 0
    for (let read = -1; read !== 0 && filled < raw.length; filled += read) read = readSync(file, raw, filled, raw.length - filled, null)
  } finally { closeSync(file) }
  const registry = validateRegistry(JSON.parse(raw.toString('utf8')))
  requirePublished()
  return registry
}
/** The targets of an optional registry file: none when no path is set or the file is absent. `others` is read only when there is a target to compare. */
function readSideTargets(path, belongs, others, unavailable) {
  if (!path) return []
  try {
    const { targets } = readSideRegistry(path)
    const taken = targets.length ? others() : []
    const clashes = target => ['host', 'tenantId', 'database', 'filestore'].some(key => taken.some(other => other[key] === target[key]))
    if (targets.some(target => !belongs(target) || clashes(target))) throw Error('side_registry_invalid')
    return targets
  } catch (error) {
    if (error.code === 'ENOENT') return []
    throw Error(unavailable)
  }
}
/** The tenant registry plus, for a restore or a demo host, that host's own registry: one resolution over both, globally unique.
 * `expiredDemo`: a demo host that no enabled demo target serves, read from a demo registry that is usable or absent. */
export function readRegistries({ registryPath, restoreRegistryPath, demoRegistryPath }, host) {
  const registry = readTenantRegistry(registryPath)
  // Stock Odoo's filestore directory is named after its database.
  if (registry.targets.some(t => t.database !== t.filestore)) throw Error('filestore_binding_invalid')
  const restoreTargets = isRestoreHost(host) ? readRestoreTargets(restoreRegistryPath, registry.targets) : []
  const isNamed = targets => targets.some(target => target.host === host.toLowerCase())
  const demoHost = isDemoHost(host) && !isNamed(registry.targets)
  const demoTargets = demoHost ? readDemoTargets(demoRegistryPath, restoreRegistryPath, registry.targets) : []
  const sideTargets = [...restoreTargets, ...demoTargets]
  return {
    registry: sideTargets.length ? { ...registry, targets: [...registry.targets, ...sideTargets] } : registry,
    restoreTenantIds: new Set(restoreTargets.map(t => t.tenantId)),
    expiredDemo: demoHost && !isNamed(demoTargets.filter(target => target.enabled)),
  }
}
/** Pipe an upstream reply to the caller, releasing the lease before the last byte: a caller that saw the response
 * complete never finds its request still running in the maintenance status. `release` is absent without release routing.
 * A reply that breaks off cuts the caller's connection too: a truncated body must never look complete or leave the caller waiting. */
export async function pipeReplyReleasingLease(reply, res, release) {
  let whole = true
  try { await pipeline(reply, res, { end: false }) } catch { whole = false; res.destroy() }
  try { await release?.() } finally { if (whole) res.end() }
}
// Export downloads at once: per guard process and per tenant. One more is refused, never queued.
const DOWNLOADS_PER_GUARD = 4
const DOWNLOADS_PER_TENANT = 2
const DOWNLOAD_RETRY_SECONDS = 60
// A download has no total deadline: it ends when neither side made progress for this long, or when a recheck finds its tenant no longer served.
// The kernel takes the next bytes only when a good part of its send buffer (up to 4 MiB) has left, so a slow line moves in steps minutes apart.
const DOWNLOAD_IDLE_MS = 300_000
const DOWNLOAD_RECHECK_MS = 30_000
// Every refusal of a download is the guard's own; whatever else Odoo answers becomes the 502.
const DOWNLOAD_REFUSALS = {
  401: { code: 'unauthorized', message: 'Sign in again to download the export.' },
  403: { code: 'forbidden', message: 'The download is not allowed.' },
  404: { code: 'not_found', message: 'The export file is not available.' },
  412: { code: 'precondition_failed', message: 'The export file changed. Start the download again.' },
  416: { code: 'range_not_satisfiable', message: 'The requested range is outside the export file.' },
  429: { code: 'rate_limited', message: 'Too many downloads are running. Try again in a minute.' },
  502: { code: 'export_download_unavailable', message: 'The export file could not be served.' },
}
function refuseDownload(res, status, contentRange) {
  const statusCode = Object.hasOwn(DOWNLOAD_REFUSALS, status) ? status : 502
  res.writeHead(statusCode, {
    'content-type': 'application/json', 'cache-control': 'no-store',
    ...(statusCode === 429 ? { 'retry-after': String(DOWNLOAD_RETRY_SECONDS) } : {}),
    ...(statusCode === 416 && contentRange ? { 'content-range': contentRange } : {}),
  })
  res.end(JSON.stringify(DOWNLOAD_REFUSALS[statusCode]))
}
/** The export downloads of one guard process, on both edges. The returned function serves one admitted request: `target` is Odoo's evented
 * port, `replyHeaders` maps Odoo's headers for a browser and `stillServed` tells whether the tenant is still served as it was at admission. */
export function createExportDownloads({ idleMs = DOWNLOAD_IDLE_MS, recheckMs = DOWNLOAD_RECHECK_MS } = {}) {
  let active = 0
  const held = new Map()
  /** The one-shot release of a slot, or null when the guard or the tenant has none left. */
  const takeSlot = tenantId => {
    const own = held.get(tenantId) ?? 0
    if (active >= DOWNLOADS_PER_GUARD || own >= DOWNLOADS_PER_TENANT) return null
    active++; held.set(tenantId, own + 1)
    let released = false
    return () => {
      if (released) return
      released = true; active--
      if (held.get(tenantId) > 1) held.set(tenantId, held.get(tenantId) - 1); else held.delete(tenantId)
    }
  }
  return (req, res, { tenantId, signedIn, target, headers, closeLease, replyHeaders, stillServed }) => {
    if (!signedIn) { refuseDownload(res, 401); return }
    const releaseSlot = takeSlot(tenantId)
    if (!releaseSlot) { refuseDownload(res, 429); return }
    // The slot is free before the caller sees the end, so the page's GET never meets the slot of its own HEAD.
    const refuse = (status, contentRange) => { releaseSlot(); refuseDownload(res, status, contentRange) }
    const upstream = http.request({ hostname: target.hostname, port: target.port, method: req.method, path: req.url, headers }, reply => {
      if (![200, 206, 304].includes(reply.statusCode)) { refuse(reply.statusCode, reply.headers['content-range']); upstream.destroy(); return }
      const file = reply.statusCode === 304 ? {} : { 'x-accel-buffering': 'no' }
      res.writeHead(reply.statusCode, { ...replyHeaders(reply.headers), ...file })
      pipeReplyReleasingLease(reply, res, () => { clearInterval(recheck); releaseSlot(); return closeLease?.() })
    })
    // Destroying the response takes the upstream with it; before the headers the upstream goes first and the caller gets the 502.
    const cut = () => { if (res.headersSent) res.destroy(); else upstream.destroy() }
    // The caller's socket is the one measure of both sides: a byte from Odoo is written to it, and Node also sees its pending write shrink
    // while Odoo waits for the caller to read. A stall right after a partly sent write is cut one period later.
    res.setTimeout(idleMs, cut)
    const recheck = setInterval(() => { if (!stillServed()) cut() }, recheckMs)
    res.once('close', () => { clearInterval(recheck); releaseSlot() })
    upstream.on('error', () => { if (!res.headersSent) refuse(502) })
    destroyUpstreamWhenCallerCloses(res, upstream, false)
    upstream.end()
  }
}
/** A GET or HEAD never carries a body on these edges: only the bodies of other methods are inspected. */
export const carriesBody = req => req.headers['transfer-encoding'] !== undefined || (req.headers['content-length'] !== undefined && Number(req.headers['content-length']) !== 0)
/** The one explicit list of requests that reach Odoo, shared by the shared and the dedicated edge: the company favicon, an employee avatar,
 * the company logo, the export file, the bus socket, the two session routes and the API on the trusted hop. Any other Odoo prefix throws (a 403 at the caller);
 * a malformed image, logo or export file request throws too. Returns whether the request goes to Odoo; false means Nuxt. */
export function admitOdooRoute(req, url, internal) {
  const favicon = /^\/web\/image\/res\.company\/[1-9][0-9]{0,9}\/logo\/32x32$/.test(url.pathname)
  const avatar = /^\/web\/image\/hr\.employee\/[1-9][0-9]{0,9}\/avatar_128$/.test(url.pathname)
  if (favicon || avatar) {
    // Reject normalized/encoded aliases rather than silently accepting traversal.
    if (req.url.split('?')[0] !== url.pathname || req.url.includes('#') || !['GET', 'HEAD'].includes(req.method ?? 'GET')) throw Error('forbidden_image_route')
    const params = [...url.searchParams]
    if (avatar ? params.length !== 0 : params.length !== 1 || url.searchParams.getAll('v').length !== 1 ||
        !/^[a-f0-9]{12}$/.test(url.searchParams.get('v') ?? '')) throw Error('forbidden_image_query')
  }
  const logo = url.pathname === '/web/binary/company_logo'
  if (logo) {
    if (!['GET', 'HEAD'].includes(req.method ?? 'GET')) throw Error('forbidden_route')
    const params = [...url.searchParams]
    if (params.length !== 2 || url.searchParams.getAll('company').length !== 1 || url.searchParams.getAll('v').length !== 1 ||
        !/^[1-9][0-9]{0,9}$/.test(url.searchParams.get('company') ?? '') ||
        !/^[a-f0-9]{12}$/.test(url.searchParams.get('v') ?? '')) throw Error('forbidden_logo_query')
  }
  const download = isExportDownloadRequest(req.url)
  if (!download && resemblesExportDownload(req.url)) throw Error('forbidden_route')
  // A browser's own request only: the web server has no use for the file, and another site's link must not start a download.
  if (download && (internal || !['GET', 'HEAD'].includes(req.method ?? 'GET') || carriesBody(req) || ['cross-site', 'same-site'].includes(req.headers['sec-fetch-site']))) throw Error('forbidden_route')
  // Company ids are scoped to the resolved database, never interpreted as tenant ids.
  // An explicit route allowlist excludes database manager, generic RPC and vendor console.
  const odoo = favicon || avatar || logo || download || (internal && url.pathname.startsWith('/api/v1/')) || url.pathname === '/websocket' || (internal && ODOO_SESSION_ROUTES.includes(url.pathname))
  if (!odoo && /^(\/web(?:\/|$)|\/odoo|\/jsonrpc|\/xmlrpc|\/json\/|\/report|\/bus|\/mail|\/discuss|\/website|\/base_setup)/.test(url.pathname)) throw Error('forbidden_route')
  return odoo
}
export function requestPlan(req, registry, token, codec) {
  const host = req.headers.host
  const tenant = { ...resolveTenantHost(host, registry.targets), host }
  const demo = isDemoTarget(tenant)
  const internal = equal(req.headers['x-liwan-proxy-token'], token)
  const supportEntry = supportRoute(req.url)
  const supportInternal = supportEntry && internal && req.url === SUPPORT_INTERNAL_ROUTE
  if (supportEntry && (req.method !== 'POST' || isDemoHost(host) || isRestoreHost(host)
      || registry.targets.find(target => target.tenantId === tenant.tenantId)?.host !== host
      || (internal ? !supportInternal || req.headers[SUPPORT_ENTRY_HEADER] !== 'server-to-server'
        : req.url !== SUPPORT_BROWSER_ROUTE || !/^application\/x-www-form-urlencoded(?:\s*;\s*charset=utf-8)?$/i.test(req.headers['content-type'] ?? ''))
      || (supportInternal && req.headers['content-type'] !== 'application/json') || supportSessionPresent(req.headers.cookie))) throw Error('forbidden_support_entry')
  if (!token || token.length < 32) throw Error('invalid_proxy_token')
  for (const name of Object.keys(req.headers)) {
    // Client forwarding headers are dropped silently below with the other routing headers (owner decision 2026-12-08).
    if (forwardingHeader.test(name)) continue
    if (forbidden.test(name) && !browserHeaders.has(name) && !(supportInternal && name === SUPPORT_ENTRY_HEADER) && !(name === CLIENT_ADDRESS_HEADER && isVisitorAddress(req.headers[name])) && !(internal && name === UI_LOCALE_HEADER && uiLocale(req.headers[name])) && !(EXPECTED_ID_HEADERS.has(name) && expectedId(req.headers[name])) && !(internal && ['x-liwan-proxy-token', 'x-liwan-tenant-revision', 'x-liwan-release-pool', 'x-liwan-release-revision', 'x-liwan-release-fence', 'x-liwan-release-admission'].includes(name))) throw Error('forbidden_header')
  }
  if (internal && req.headers['x-liwan-tenant-revision'] !== String(tenant.registryRevision)) throw Error('stale_binding')
  if (!req.url.startsWith('/') || req.url.startsWith('//') || /[\\\r\n]/.test(req.url)) throw Error('invalid_path')
  const integration = isIntegrationApiRequest(req.url)
  if (!integration && resemblesIntegrationApi(req.url)) throw Error('invalid_path')
  // The edge always sets the visitor address on this namespace; a request without one lost it to a Connection-header nomination, so it is refused. The trusted hop's is optional.
  if (integration && !internal && !isVisitorAddress(req.headers[CLIENT_ADDRESS_HEADER])) throw Error('forbidden_header')
  const url = new URL(req.url, 'http://boundary.invalid')
  for (const key of url.searchParams.keys()) if (selectors.test(key)) throw Error('forbidden_selector')
  if (url.pathname === '/websocket') {
    // Browser-only HTTPS surface: missing/null Origin is not an authenticated exception.
    const origins = (req.rawHeaders ?? []).filter((_, i) => i % 2 === 0 && req.rawHeaders[i].toLowerCase() === 'origin')
    if (origins.length > 1 || req.headers.origin !== `https://${host}`) throw Error('forbidden_origin')
  }
  const odoo = admitOdooRoute(req, url, internal)
  const headers = { ...req.headers }
  for (const key of Object.keys(headers)) if (forbidden.test(key) && (odoo || !browserHeaders.has(key))) delete headers[key]
  delete headers.authorization
  // The AI usage report is the one request that carries a credential: the bearer the Nuxt server derives for the tenant's database (issue #557).
  // Only the trusted hop (the proxy token) on the exact target can pass it; a browser's header on any path was removed above.
  const serviceBearer = req.headers.authorization
  if (internal && odoo && isServiceAuthorizedRequest(req.method, req.url) && typeof serviceBearer === 'string' && BEARER_KEY.test(serviceBearer)) headers.authorization = serviceBearer
  // An integration key is the one credential a browser's request may carry through both hops: one single-valued header of a plain bearer shape.
  if (integration && isIntegrationBearer(req)) headers.authorization = req.headers.authorization
  if (internal && uiLocale(req.headers[UI_LOCALE_HEADER])) headers[UI_LOCALE_HEADER] = req.headers[UI_LOCALE_HEADER]
  // Validated above; Odoo gets them only on the trusted API hop, the Nuxt hop gets them from the browser.
  if (!odoo || (internal && url.pathname.startsWith('/api/v1/'))) for (const name of EXPECTED_ID_HEADERS) if (req.headers[name] !== undefined) headers[name] = req.headers[name]
  // The namespace never takes a cookie: a stale session cookie on it neither throws nor reaches a hop.
  const cookies = integration ? [] : hopCookies(headers.cookie, internal)
  const sessions = sessionPairs(cookies)
  let session = null
  let clearSession = false
  if (sessions.length) {
    try {
      if (sessions.length > 1) throw Error('ambiguous_session')
      session = codec.open(sessions[0].slice(sessionCookieName.length), tenant)
    } catch (error) {
      // Recovery never authenticates the rejected identity or bypasses the tenant boundary.
      const method = req.method ?? 'GET'
      const recovery = !internal && !odoo && req.url.split('?')[0] === url.pathname && !req.url.includes('#') && (
        (url.pathname === '/login' && ['GET', 'HEAD'].includes(method)) ||
        (['/api/auth/login', '/api/auth/logout'].includes(url.pathname) && method === 'POST') ||
        (demo && ((url.pathname === '/demo/enter' && ['GET', 'HEAD'].includes(method)) || (url.pathname === demoEnterApi && method === 'POST')))
      )
      if (!recovery) throw error
      clearSession = true
    }
  }
  const method = req.method ?? 'GET'
  const websocket = url.pathname === '/websocket'
  // The bus is a browser's upgrade of a signed-in session and nothing else: no other method, no plain request, no anonymous socket.
  if (websocket && (method !== 'GET' || String(req.headers.upgrade).toLowerCase() !== 'websocket' || !session)) throw Error('forbidden_websocket')
  const exact = req.url.split('?')[0] === url.pathname && !req.url.includes('#')
  const devicePath = internal ? '/api/v1/auth/device' : '/api/auth/device'
  const forgetPath = internal ? '/api/v1/me/devices' : devicePath
  const verifyPath = internal ? '/api/v1/auth/verify' : '/api/auth/verify'
  const signIn = internal && method === 'POST' && req.url === SIGN_IN_ROUTE
  // Both hops of a sign-in carry the remembered device: Odoo counts a holder's wrong passwords apart from everyone else's by it.
  const readDevice = signIn || (exact && ((method === 'POST' && (url.pathname === devicePath || (!internal && url.pathname === '/api/auth/login')))
    || (method === 'DELETE' && url.pathname === forgetPath)))
  // The one-time link into a demo workspace signs in on both hops at once, so its answer carries the device cookie too.
  const writeDevice = exact && method === 'POST' && ([devicePath, verifyPath].includes(url.pathname) || (demo && !internal && url.pathname === demoEnterApi))
  const device = readDevice ? devicePair(cookies) : null
  // Keep the signed envelope on the Nuxt hop; unwrap ONLY at the Odoo hop.
  if (odoo) {
    headers.cookie = odooCookieHeader(session && `${sessionCookieName}${session.sid}`, device)
  } else {
    headers.cookie = cookies.filter(value =>
      !(clearSession && value.startsWith(sessionCookieName)) && (device || !value.startsWith(deviceCookieName))).join('; ')
    if (!headers.cookie) delete headers.cookie
  }
  if (integration) delete headers.cookie
  if (supportInternal) {
    // A server exchange carries only its fixed schema and trusted locale. In particular no browser
    // credential, Origin, Fetch Metadata, user-agent or arbitrary client header may reach Odoo.
    for (const name of Object.keys(headers)) if (!['content-type', 'content-length', UI_LOCALE_HEADER].includes(name)) delete headers[name]
    headers[SUPPORT_ENTRY_HEADER] = 'server-to-server'
  }
  headers.host = odoo ? tenant.database : host
  // Validated above. Of the hops to Odoo only two read it: the integration namespace for its per-client limit, the sign-in for its failure counter.
  if ((!odoo || integration || signIn) && req.headers[CLIENT_ADDRESS_HEADER] !== undefined) headers[CLIENT_ADDRESS_HEADER] = req.headers[CLIENT_ADDRESS_HEADER]
  if (!odoo) {
    headers['x-liwan-proxy-token'] = token
    headers['x-liwan-tenant-revision'] = String(tenant.registryRevision)
  }
  const signedIn = Boolean(session)
  // Odoo answers any request with a session of its own, an anonymous one too. Only a request that already held a session, or the
  // trusted hop's sign-in or successful support exchange on its exact target, gets it sealed.
  const sealSession = signedIn || supportInternal || signIn
  const signOut = odoo && url.pathname === SIGN_OUT_ROUTE
  return { tenant, demo, internal, odoo, websocket, download: isExportDownloadRequest(req.url), session, signedIn, sealSession, signIn, signOut, headers, path: url.pathname + url.search, clearSession, writeDevice, supportEntry }
}
/** The Set-Cookie of an envelope for the rest of its life, or null when it does not open: it is no session of this tenant, or its time is up. */
function envelopeCookie(prefix, envelope, codec, tenant) {
  try { return sessionCookie(prefix, envelope, codec.open(envelope, tenant).remaining) } catch { return null }
}
const clearsSession = cookie => /^session_id=(?:;|$)|max-age=0(?:;|$)/i.test(cookie)
/** Whether Odoo's reply ends the session its request held: it signs out, clears the cookie or names another id. A sign-in ends it even
 * under the same id, which starts a new life there. */
const replacesSession = (cookies, { odoo, session, signIn, signOut }) => odoo && session !== null && cookies.some(cookie =>
  cookie.startsWith(sessionCookieName) && (signIn || signOut || clearsSession(cookie) || cookie.split(';')[0] !== `${sessionCookieName}${session.sid}`))
/** The Set-Cookie list of the reply to one planned request: prefixed for a browser, Odoo's own names for the web server's trusted hop. */
function cookiesForBrowser(cookies, codec, { tenant, odoo, internal, writeDevice, session, sealSession, signIn, signOut }) {
  const prefix = internal ? '' : HOST_PREFIX
  const deviceCount = cookies.filter(cookie => cookie.startsWith(deviceCookieName)).length
  return cookies.map(cookie => {
    const first = cookie.split(';')[0]
    if (first.startsWith(deviceCookieName)) {
      if (!writeDevice || deviceCount !== 1) return null
      const token = first.slice(deviceCookieName.length)
      const deletion = !token && /;\s*max-age=0(?:;|$)/i.test(cookie)
      if (!deletion && !deviceToken.test(token)) return null
      return `${prefix}${first}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=${deletion ? 0 : isDemoTarget(tenant) ? DEMO_SESSION_TTL : deviceMaxAge}`
    }
    const isSession = first.startsWith(sessionCookieName)
    if (!odoo && !isSession) return cookie
    if (!isSession) return null // no unreviewed Odoo cookie scope
    const value = first.slice(sessionCookieName.length)
    // Sign-out answers with a fresh anonymous session: the caller only loses the one it had.
    if (signOut || clearsSession(cookie)) return clearedSessionCookie(prefix)
    // Odoo rotating the id does not restart the session's life; a sign-in does, over the session its request still held too.
    if (odoo) return sealSession ? envelopeCookie(prefix, codec.seal(value, tenant, signIn ? undefined : session?.startedAt), codec, tenant) : null
    // The web server relays the envelope this guard sealed on its Odoo hop; anything else it sets under that name is not a session.
    return envelopeCookie(prefix, value, codec, tenant)
  }).filter(Boolean)
}
/** Whether a reply may carry a renewed session: its `Cache-Control` keeps it out of every shared cache (`private` or `no-store`, without
 * a field list), or it has none and the guard adds `private`. */
const admitsRenewal = cacheControl => cacheControl === undefined || cacheControl.toLowerCase().split(',').some(directive => ['private', 'no-store'].includes(directive.trim()))
/** The renewed cookie of the session a browser's request was admitted with, or null. A reply that sets or clears the session itself wins,
 * and a session Odoo has replaced or ended since is not put back. The web server's hop is left alone: the browser's own reply renews. */
function renewalCookie(replyHeaders, cookies, codec, retired, { tenant, internal, session }) {
  if (!session || internal || retired.has(session.sid) || !admitsRenewal(replyHeaders['cache-control']) || cookies.some(cookie => cookie.startsWith(HOST_PREFIX + sessionCookieName))) return null
  const envelope = codec.renew(session, tenant)
  return envelope && envelopeCookie(HOST_PREFIX, envelope, codec, tenant)
}
// One audit line per refused request: reason code, method, path and tenant host only.
// Header values, cookies, tokens and the query string are never logged; a path segment is kept only as a short lowercase word or a numeric id, any other segment (a token) becomes `*`.
const auditPath = url => String(url ?? '').split('?')[0].split('#')[0].slice(0, 200).split('/').map(s => /^(?:[a-z][a-z0-9_-]{0,31}|\d{1,12})?$/.test(s) ? s : '*').join('/')
function auditRefusal(req, error) {
  // A tenant in maintenance is operational, not an attack: it answers like any unknown host (AC-01) and is not audited.
  // Any other release-route failure is also a 403 to the caller, so it gets its own internal event; the log is never visible to the caller.
  // Only the stuck registry barrier keeps the boundary event among the 503-coded errors: a monitor tells it from a tenant refusal by its reason code.
  const release = error.statusCode === 503 && error.code !== 'tenant_registry_unavailable'
  if (release && error.message === 'tenant_maintenance') return
  const reason = /^[a-z_]{1,64}$/.test(error.message) ? error.message : 'unknown'
  console.error(JSON.stringify({
    event: release ? 'release_route_unavailable' : 'tenant_boundary_rejected',
    reason,
    method: String(req.method ?? 'GET').slice(0, 16),
    path: auditPath(req.url),
    host: String(req.headers?.host ?? '').slice(0, 200)
  }))
}
/**
 * A stuck publication barrier is an unavailable service, not a security refusal: answer 503 with a
 * machine-readable code so clients and operators can tell the two apart. It is answered identically for
 * every host, unknown ones included, so it reveals no tenant. Every other refusal, including a tenant in
 * maintenance or with an unavailable release route, keeps the 403 `tenant_boundary_rejected` contract, so
 * it cannot be told apart from an unknown host (AC-01).
 */
export function refusalResponse(error) {
  if (error?.statusCode === 503 && error.code === 'tenant_registry_unavailable') {
    return { statusCode: 503, contentType: 'application/json', body: JSON.stringify({ code: 'tenant_registry_unavailable', message: 'The tenant registry is not currently published. The service is unavailable, not refusing this tenant.' }) }
  }
  return { statusCode: 403, contentType: 'text/plain; charset=utf-8', body: 'tenant_boundary_rejected' }
}
/** Where a visitor of an ended demo is sent, exactly as configured; '' keeps the ordinary refusal. An unusable value is reported once
 * and ignored: it must not stop the guard for every tenant. */
function expiredDemoLocation(value) {
  if (!value) return ''
  if (/^https:\/\/[\x21-\x7e]+$/.test(value) && URL.canParse(value)) return value
  console.error(JSON.stringify({ event: 'demo_expired_url_invalid', reason: 'LIWAN_DEMO_EXPIRED_URL must be an absolute https URL' }))
  return ''
}
/** A browser's own visit: not a forwarded hop and not an upgrade. */
const isPlainVisit = req => ['GET', 'HEAD'].includes(req.method ?? 'GET') && req.headers['x-liwan-proxy-token'] === undefined && req.headers.upgrade === undefined
export function createGuard({ registryPath, restoreRegistryPath = '', demoRegistryPath = '', demoExpiredUrl = '', proxyToken, prospectHost = '', keys, activeKid, odooUrl, webUrl, wsUrl, restoreOdooUrl = '', restoreWsUrl = '', releaseRoutesDir, releaseAssetsDir, socketRecheckMs = SOCKET_RECHECK_MS, exportDownload = {} }) {
  if (releaseAssetsDir !== undefined) {
    if (!releaseRoutesDir) throw Error('release_assets_require_routes')
    validateAssetStore(releaseAssetsDir)
  }
  const codec = sessionCodec(keys, activeKid)
  const retired = createRetiredSessions()
  // The bus and the export download need Odoo's evented port. No fallback to the worker port: a long download would be killed there with its worker.
  if (!wsUrl) throw Error("evented_upstream_required: set LIWAN_GUARD_WS_URL to Odoo's evented port, not its HTTP worker port")
  const upstreams = [odooUrl, webUrl, wsUrl].map(v => new URL(v))
  // Restored databases live in the restore Postgres, so a restore host is served by restore-odoo, never by the tenant Odoo.
  if (restoreRegistryPath && !restoreOdooUrl) throw Error('restore_upstream_required')
  if (restoreRegistryPath && !restoreWsUrl) throw Error("evented_upstream_required: set LIWAN_GUARD_RESTORE_WS_URL to restore-odoo's evented port, not its HTTP worker port")
  const restoreUpstreams = restoreRegistryPath ? [restoreOdooUrl, webUrl, restoreWsUrl].map(v => new URL(v)) : upstreams
  if ([...upstreams, ...restoreUpstreams].some(u => u.protocol !== 'http:' || u.username || u.password)) throw Error('private_http_upstreams_required')
  const expiredLocation = expiredDemoLocation(demoExpiredUrl)
  const registryPaths = { registryPath, restoreRegistryPath, demoRegistryPath }
  const createReleaseLease = orderedReleaseLeases()
  const serveExportDownload = createExportDownloads(exportDownload)
  const plan = async req => {
    const prospect = prospectPlan(req, prospectHost, proxyToken)
    if (prospect) return prospect
    const { registry, restoreTenantIds, expiredDemo } = readRegistries(registryPaths, req.headers.host)
    if (expiredDemo && expiredLocation && isPlainVisit(req)) return { redirect: expiredLocation }
    const p = requestPlan(req, registry, proxyToken, codec)
    p.restore = restoreTenantIds.has(p.tenant.tenantId)
    // Neither a restore target nor a demo has a release route; with release routing on it is refused rather than leased.
    if (p.restore && releaseRoutesDir) throw Error('restore_release_routes_unsupported')
    if (p.demo && releaseRoutesDir) throw Error('demo_release_routes_unsupported')
    if (!releaseRoutesDir) return p
    if (p.internal && p.path === '/_liwan/release-status') return { ...p, status: true }
    const pinHeaders = ['x-liwan-release-pool', 'x-liwan-release-revision', 'x-liwan-release-fence']
    const hasPin = pinHeaders.some(key => req.headers[key] !== undefined)
    const pin = p.internal && hasPin ? { poolId: req.headers[pinHeaders[0]], routeRevision: Number(req.headers[pinHeaders[1]]), fence: Number(req.headers[pinHeaders[2]]) } : undefined
    const lease = await createReleaseLease(releaseRoutesDir, p.tenant, pin, 'http', p.internal ? req.headers['x-liwan-release-admission'] : undefined)
    if (!p.odoo) {
      p.headers['x-liwan-release-pool'] = lease.context.poolId
      p.headers['x-liwan-release-revision'] = String(lease.context.routeRevision)
      p.headers['x-liwan-release-fence'] = String(lease.context.fence)
      p.headers['x-liwan-release-admission'] = lease.context.admissionId
    }
    return { ...p, release: lease.context, closeLease: lease.release }
  }
  /** A reply's headers with its cookies as the caller must hold them. */
  const browserReplyHeaders = (headers, p) => {
    const issued = headers['set-cookie'] ?? []
    if (replacesSession(issued, p)) retired.add(p.session.sid)
    const cookies = cookiesForBrowser(issued, codec, p)
    const renewal = renewalCookie(headers, cookies, codec, retired, p)
    return renewal ? { ...headers, 'cache-control': headers['cache-control'] ?? 'private', 'set-cookie': [...cookies, renewal] } : { ...headers, 'set-cookie': cookies }
  }
  const refuse = (req, res, error) => {
    auditRefusal(req, error)
    const refusal = refusalResponse(error)
    res.writeHead(refusal.statusCode, { 'content-type': refusal.contentType, ...(supportRoute(req.url) ? { 'cache-control': 'no-store', 'referrer-policy': 'no-referrer' } : {}) })
    res.end(refusal.body)
  }
  // Recheck the original authority, never re-admit a stream. Only an explicitly verified web-only drain
  // can keep a prior generation alive; its durable lease and unchanged shared backends remain required.
  const stillAdmitted = (req, p, resolveCurrent) => {
    try {
      const current = resolveCurrent(readRegistries(registryPaths, req.headers.host).registry)
      if (['tenantId', 'registryRevision', 'database', 'filestore'].some(key => current[key] !== p.tenant[key])) return false
      if (!p.release) return true
      const route = readReleaseRoute(releaseRoutesDir, p.tenant.tenantId)
      const pools = readReleasePools(releaseRoutesDir)
      const selected = selectReleaseRoute(current, route, pools, p.release)
      const sameBackend = candidate => ['odooUrl', 'wsUrl', 'aiUrl', 'aiStateVersion'].every(key => candidate[key] === p.release[key])
      if (selected.releaseId !== p.release.releaseId || !sameBackend(selected) || !isReleaseContinuation(releaseRoutesDir, p.tenant.tenantId, p.release, p.release.admissionId)) return false
      if (route.poolId === p.release.poolId && route.routeRevision === p.release.routeRevision && route.fence === p.release.fence) return true
      return route.drainMode === 'web-only' && sameBackend(selectReleaseRoute(current, route, pools))
    } catch { return false }
  }
  // An open socket also needs a session envelope that still opens. A download does not: the file may take longer than the envelope has left.
  const socketStillAllowed = (req, p) => stillAdmitted(req, p, registry => requestPlan(req, registry, proxyToken, codec).tenant)
  const downloadStillServed = (req, p) => stillAdmitted(req, p, registry => resolveTenantHost(req.headers.host, registry.targets))
  const server = http.createServer(async (req, res) => {
    let p
    try { p = await plan(req) } catch (error) { refuse(req, res, error); return }
    if (p.redirect) { res.writeHead(302, { location: p.redirect, 'cache-control': 'no-store' }); res.end(); return }
    if (p.supportEntry) { res.setHeader('cache-control', 'no-store'); res.setHeader('referrer-policy', 'no-referrer') }
    // The bus is served by the upgrade handler only; a request that did not upgrade never reaches Odoo.
    if (p.websocket) { p.closeLease?.(); refuse(req, res, Error('forbidden_websocket')); return }
    if (p.status) {
      try {
        const route = readReleaseRoute(releaseRoutesDir, p.tenant.tenantId, true)
        const directory = join(releaseRoutesDir, 'leases', p.tenant.tenantId)
        const leases = existsSync(directory) ? readdirSync(directory).filter(x => x.endsWith('.json')).map(x => JSON.parse(readFileSync(join(directory, x), 'utf8'))) : []
        res.setHeader('content-type', 'application/json')
        res.end(JSON.stringify({ routeRevision: route.routeRevision, fence: route.fence, poolId: route.poolId, releaseId: route.releaseId, maintenance: existsSync(join(releaseRoutesDir, `${p.tenant.tenantId}.maintenance`)), leases: leases.map(x => ({ poolId: x.poolId, operation: x.operation })) }))
      } catch { res.writeHead(503); res.end('release_status_unavailable') }
      return
    }
    if (p.closeLease) {
      res.once('finish', p.closeLease); res.once('close', p.closeLease)
      // The lease was written off the event loop: a caller that left meanwhile has already had its `close`.
      if (res.closed || req.socket.destroyed) { p.closeLease(); return }
    }
    if (releaseAssetsDir !== undefined && (isReleaseAssetRequest(req.url) || isReleaseAssetRequest(p.path))) {
      if (!['GET', 'HEAD'].includes(req.method)) { res.writeHead(405, { allow: 'GET, HEAD' }); res.end(); return }
      const asset = readAsset(releaseAssetsDir, req.url)
      if (!asset) { res.writeHead(404, { 'cache-control': 'no-store' }); res.end('release_asset_not_found'); return }
      if (req.headers['if-none-match'] === asset.headers.etag) { res.writeHead(304, asset.headers); res.end(); return }
      res.writeHead(200, asset.headers); res.end(req.method === 'HEAD' ? undefined : asset.body); return
    }
    if (p.download) {
      serveExportDownload(req, res, {
        tenantId: p.tenant.tenantId, signedIn: p.signedIn, headers: p.headers, closeLease: p.closeLease,
        target: p.release ? new URL(p.release.wsUrl) : (p.restore ? restoreUpstreams : upstreams)[2],
        replyHeaders: headers => browserReplyHeaders(headers, p), stillServed: () => downloadStillServed(req, p),
      })
      return
    }
    // Auth DB is injected by our BFF, never accepted from public clients.
    let body
    let releaseBody = () => {}
    // H3/radix accepts one trailing slash on these BFF routes. Bound the same aliases.
    const publicPath = p.path.split('?')[0].replace(/\/$/, '')
    const demoCall = p.prospect ? publicDemoApi.test(publicPath) : p.demo && [demoEnterApi, demoQuoteApi].includes(publicPath)
    const publicBodyLimit = p.supportEntry ? (p.internal ? SUPPORT_JSON_LIMIT : SUPPORT_FORM_LIMIT) : p.prospect && publicPath === humanCheckApi ? 4096 : p.internal ? undefined : demoCall ? DEMO_BODY_LIMIT
      : publicAuthBodyLimits[publicPath] ?? (publicPath.startsWith('/api/auth/') ? PUBLIC_AUTH_BODY_LIMIT : undefined)
    if ((p.odoo || publicBodyLimit !== undefined || p.path.startsWith('/api/auth/')) && !['GET', 'HEAD'].includes(req.method)) {
      try {
        releaseBody = await (p.internal ? acquireInternalBody : demoCall ? acquireDemoBody : acquireExternalBody)(req, res)
        body = await readBodyBytes(req, res, publicBodyLimit ?? 16 * 1024 * 1024)
        // Provider callbacks (Twilio) post signed form bodies: inspect the keys, forward the raw bytes.
        const hookPath = p.path.split('?')[0]
        const formHook = req.method === 'POST' && (integrationHookPath.test(hookPath) || hookPath === '/api/v1/inbox/hooks/whatsapp') &&
          String(req.headers['content-type']).split(';')[0].trim().toLowerCase() === 'application/x-www-form-urlencoded'
        if (p.supportEntry) {
          inspectSupportBody(body, p.internal)
        } else if (body.length && formHook) {
          for (const key of new URLSearchParams(body.toString()).keys()) if (selectors.test(key) || /[$.]/.test(key)) throw Error()
        } else if (body.length) {
          if (!String(req.headers['content-type']).startsWith('application/json')) throw Error()
          const json = JSON.parse(body.toString())
          const namesDemoSession = p.prospect && publicPath === demoStatusApi
          const inspect = (value, path = '') => {
            if (!value || typeof value !== 'object') return
            for (const [key, val] of Object.entries(value)) {
              const allowed = (namesDemoSession && value === json && key === 'session_id') || (p.internal && p.path === SIGN_IN_ROUTE && path === 'params' && key === 'db' && val === p.tenant.database)
              if (selectors.test(key) && !allowed) throw Error()
              inspect(val, path ? `${path}.${key}` : key)
            }
          }
          inspect(json)
        }
      } catch (error) {
        releaseBody()
        if (error.statusCode === 502) {
          if (!res.destroyed) { res.writeHead(502, { 'content-type': 'application/json', connection: 'close' }); res.end(JSON.stringify(error.data)) }
        } else if (publicBodyLimit !== undefined) {
          const oversized = error.statusCode === 413
          res.writeHead(oversized ? 413 : 400, { 'content-type': 'application/json', connection: 'close' })
          res.end(JSON.stringify(oversized ? { code: 'payload_too_large', message: 'The request body exceeds the allowed size.' } : { code: 'invalid_request', message: 'The request body is invalid.' }))
        } else { res.writeHead(400); res.end('invalid_upstream_body') }
        return
      }
    }
    const target = p.release ? new URL(p.odoo ? p.release.odooUrl : p.release.webUrl) : (p.restore ? restoreUpstreams : upstreams)[p.odoo ? 0 : 1]
    const upstream = http.request({ hostname: target.hostname, port: target.port, path: p.path, method: req.method, headers: p.headers }, reply => {
      if (p.supportEntry) {
        const chunks = []; let bytes = 0
        const reject = () => { reply.destroy(); upstream.destroy(); if (!res.headersSent) refuse(req, res, Error('invalid_support_response')) }
        reply.on('data', chunk => { bytes += chunk.length; if (bytes > 4096) reject(); else chunks.push(chunk) })
        reply.on('error', reject)
        reply.on('end', () => {
          try {
            const cookies = reply.headers['set-cookie'] ?? []
            const validStatus = p.internal ? reply.statusCode === 200 : reply.statusCode === 303 && reply.headers.location === '/'
            const answer = Buffer.concat(chunks)
            if (!validStatus || cookies.length !== 1 || !cookies[0].startsWith(sessionCookieName) || /;\s*max-age=0(?:;|$)/i.test(cookies[0])) throw Error('invalid_support_response')
            if (p.internal && !/^\s*\{\s*"ok"\s*:\s*true\s*\}\s*$/.test(answer.toString('utf8'))) throw Error('invalid_support_response')
            const value = cookies[0].split(';')[0].slice(sessionCookieName.length)
            if (p.internal) {
              if (!/^[A-Za-z0-9_-]{1,256}$/.test(value)) throw Error('invalid_support_response')
            } else codec.open(value, p.tenant)
            const headers = browserReplyHeaders(reply.headers, p)
            if (headers['set-cookie']?.length !== 1) throw Error('invalid_support_response')
            headers['cache-control'] = 'no-store'; headers['referrer-policy'] = 'no-referrer'
            delete headers.etag; delete headers['last-modified']
            if (!p.odoo) applyDocumentHeaders(headers, p.path)
            res.writeHead(reply.statusCode, headers); res.end(answer)
          } catch { reject() }
        })
        return
      }
      const headers = browserReplyHeaders(reply.headers, p)
      // A browser document from Nuxt gets the shared edge's security headers; Odoo's JSON,
      // reports and downloads do not, exactly as on the dedicated edge (issue #480).
      if (!p.odoo) applyDocumentHeaders(headers, p.path)
      if (p.clearSession) {
        headers['cache-control'] = 'no-store'
        // A successful login may already replace the rejected cookie; never delete its replacement.
        if (!(headers['set-cookie'] ?? []).some(cookie => cookie.startsWith(HOST_PREFIX + sessionCookieName))) {
          headers['set-cookie'] = [...(headers['set-cookie'] ?? []), clearedSessionCookie(HOST_PREFIX)]
        }
      }
      res.writeHead(reply.statusCode, headers); pipeReplyReleasingLease(reply, res, p.closeLease)
    })
    // Keep credit through actual continuation settlement, even when an internal caller closes.
    upstream.once('close', releaseBody)
    // After the headers a failure also breaks the reply, and its pipe cuts the caller.
    upstream.on('error', () => { if (!res.headersSent) { res.writeHead(502); res.end() } })
    // Nuxt can reject an API upload before its body ends, and a hung target must not pin a body credit.
    destroyUpstreamWhenCallerCloses(res, upstream, p.internal)
    if (body) upstream.end(body); else req.pipe(upstream)
  })
  server.on('upgrade', async (req, socket, head) => {
    let p
    try { p = await plan(req); if (!p.websocket) throw Error('forbidden_route') } catch (error) { auditRefusal(req, error); p?.closeLease?.(); socket.end(`HTTP/1.1 ${refusalResponse(error).statusCode === 503 ? '503 Service Unavailable' : '403 Forbidden'}\r\nConnection: close\r\n\r\n`); return }
    if (p.closeLease) socket.once('close', p.closeLease)
    if (socket.destroyed) { p.closeLease?.(); return }
    const target = p.release ? new URL(p.release.wsUrl) : (p.restore ? restoreUpstreams : upstreams)[2]
    const upstream = http.request({ hostname: target.hostname, port: target.port, path: p.path, headers: p.headers })
    upstream.on('upgrade', (reply, remote, remoteHead) => {
      // The browser left during the Odoo handshake: there is no peer to pair this socket with.
      if (socket.destroyed || socket.readableEnded) { remote.destroy(); return }
      const headers = browserReplyHeaders(reply.headers, p)
      socket.write(`HTTP/1.1 101 Switching Protocols\r\n${Object.entries(headers).flatMap(([k,v]) => (Array.isArray(v) ? v : [v]).map(x => `${k}: ${x}\r\n`)).join('')}\r\n`)
      if (remoteHead.length) socket.write(remoteHead)
      if (head.length) remote.write(head)
      remote.pipe(socket); socket.pipe(remote)
      // Bounded revocation latency without cutting a healthy socket: it ends only when its admission no longer holds.
      const timer = setInterval(() => { if (!socketStillAllowed(req, p)) teardown() }, socketRecheckMs)
      const teardown = () => { clearInterval(timer); remote.destroy(); socket.destroy() }
      // A websocket has no half-open state: when either side finishes, fails or closes, both go with the recheck, so no pair, timer or lease outlives its peer.
      for (const side of [socket, remote]) for (const event of ['end', 'close', 'error']) side.on(event, teardown)
    })
    upstream.on('response', reply => { socket.end(`HTTP/1.1 ${reply.statusCode} Rejected\r\nConnection: close\r\n\r\n`); reply.resume() })
    // A browser that leaves before Odoo answers takes the pending handshake with it. The socket is read from now on,
    // because a paused one never reports that its peer finished; a client has nothing to send before the 101.
    const abort = () => { upstream.destroy(); socket.destroy() }
    socket.once('end', abort); socket.once('close', abort); socket.resume()
    upstream.on('error', () => socket.destroy()); upstream.end()
  })
  return server
}
