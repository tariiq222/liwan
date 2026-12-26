/** Dedicated local release edge. No shared cookie envelope or vendor lookup; the browser cookie names are the shared edge's. */
import http from 'node:http'
import { createBodyAdmission, destroyUpstreamWhenCallerCloses, readBodyBytes } from '../../apps/web/server/utils/bufferAdmission.mjs'
import { timingSafeEqual } from 'node:crypto'
import { isIP } from 'node:net'
import { existsSync, lstatSync, readFileSync, readdirSync, realpathSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { orderedReleaseLeases, readReleaseRoute, readReleasePools } from '../../apps/web/server/utils/releaseRouting.ts'
import { isReleaseAssetRequest, readAsset, validateAssetStore } from '../../apps/web/server/utils/releaseAssets.ts'
import { ODOO_SESSION_ROUTES, admitOdooRoute, carriesBody, createExportDownloads, hopCookies, hostPrefixedCookie, isExportDownloadRequest, isIntegrationApiRequest, isIntegrationBearer, pipeReplyReleasingLease, resemblesIntegrationApi } from './guard.mjs'
import { BEARER_KEY, isServiceAuthorizedRequest } from '../../apps/web/server/utils/serviceAuthorization.ts'
import { applyDocumentHeaders } from './securityHeaders.mjs'

// Client forwarding headers are dropped by cleanHeaders, not refused (owner decision 2026-12-08).
const forwardingHeader = /^(forwarded$|x-forwarded-)/i
const privateHeader = /^(x-odoo-|x-openerp-|x-liwan-|forwarded$|x-forwarded-)/i
const selectors = /^(db|database|session_id|sid)$/i
// Match the BFF's fixed public auth budgets before this edge buffers JSON.
// Separate hop pools avoid a public BFF request deadlocking its internal continuation.
const acquireExternalBody = createBodyAdmission('session')
const acquireInternalBody = createBodyAdmission('session')
const publicAuthBodyLimits = { '/api/auth/login': 64 * 1024 }
const pinNames = ['x-liwan-release-pool', 'x-liwan-release-revision', 'x-liwan-release-fence']
const internalNames = new Set(['x-liwan-proxy-token', 'x-liwan-tenant-revision', ...pinNames, 'x-liwan-release-admission'])
// The UI language the web proxy forwards on its trusted hop: ar or en, nothing else.
const UI_LOCALE_HEADER = 'x-liwan-ui-locale'
const uiLocale = value => value === 'ar' || value === 'en'
// Preconditions the fiscal write states about its sign-in user and company; Odoo compares them with the session, they select nothing.
// A plain positive decimal no wider than an exact JavaScript integer, as odoo-addons/liwan_finance/controllers/finance_setup.py requires.
const EXPECTED_ID_HEADERS = new Set(['x-liwan-expected-user-id', 'x-liwan-expected-company-id'])
const expectedId = value => typeof value === 'string' && /^[1-9][0-9]{0,15}$/.test(value) && Number(value) <= Number.MAX_SAFE_INTEGER
const edgeNames = new Set(['x-liwan-client-ip', 'x-liwan-client-host', 'x-liwan-client-proto'])
const equal = (a, b) => typeof a === 'string' && typeof b === 'string' && Buffer.byteLength(a) === Buffer.byteLength(b) && timingSafeEqual(Buffer.from(a), Buffer.from(b))
const fail = (statusCode = 403) => Object.assign(Error('dedicated_boundary_rejected'), { statusCode })

export function readLocalBinding(path) {
  const absolute = resolve(path ?? '')
  if (!path || absolute !== path || realpathSync(absolute) !== absolute) throw fail()
  const info = lstatSync(absolute)
  if (!info.isFile() || info.isSymbolicLink() || info.size > 65536) throw fail()
  const value = JSON.parse(readFileSync(absolute, 'utf8'))
  const fields = ['tenantId', 'database', 'filestore', 'identityRevision', 'host', 'commercialMode']
  if (!value || Object.keys(value).sort().join() !== fields.sort().join()) throw fail()
  if (['tenantId', 'database', 'filestore'].some(key => typeof value[key] !== 'string' || !/^[a-z][a-z0-9_-]{0,62}$/.test(value[key]))) throw fail()
  if (!Number.isSafeInteger(value.identityRevision) || value.identityRevision < 1 || !['saas', 'non_saas'].includes(value.commercialMode)) throw fail()
  if (typeof value.host !== 'string' || value.host.length > 253 || !value.host.split('.').every(label => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label))) throw fail()
  return Object.freeze(value)
}

/** Whether the request carries exactly one non-empty session cookie (a browser's under its `__Host-` name; an unprefixed pair from a browser is planted and dropped by hopCookies).
 * It refuses a socket with no session cookie. It does not validate the value: the dedicated edge has no session codec, Odoo authenticates the session. */
const hasSession = (cookie, internal) => { const sessions = hopCookies(cookie, internal).filter(value => value.startsWith('session_id=')); return sessions.length === 1 && sessions[0].length > 'session_id='.length }
function cleanHeaders(headers) {
  const result = { ...headers }
  const nominated = String(result.connection ?? '').split(',').map(name => name.trim().toLowerCase()).filter(Boolean)
  for (const name of [...nominated, 'connection', 'proxy-connection', 'keep-alive', 'te', 'trailer', 'transfer-encoding', 'proxy-authenticate', 'proxy-authorization']) delete result[name]
  for (const name of Object.keys(result)) if (privateHeader.test(name)) delete result[name]
  return result
}
/** A reply's headers for its caller: a browser gets the guarded cookies under their `__Host-` names, a trusted hop gets them as Odoo set them. */
function browserReplyHeaders(headers, internal) {
  const copy = { ...headers }
  if (!internal && copy['set-cookie']) copy['set-cookie'] = copy['set-cookie'].map(hostPrefixedCookie)
  return copy
}
function inspectBody(value, binding, internal, auth, path = '') {
  if (!value || typeof value !== 'object') return
  for (const [key, item] of Object.entries(value)) {
    if (selectors.test(key) && !(internal && auth && path === 'params' && key === 'db' && item === binding.database)) throw fail()
    inspectBody(item, binding, internal, auth, path ? `${path}.${key}` : key)
  }
}
async function bodyFor(req, res, binding, internal, path, maxBytes = 16 * 1024 * 1024) {
  if (['GET', 'HEAD'].includes(req.method ?? 'GET')) return null
  const body = await readBodyBytes(req, res, maxBytes)
  const content = String(req.headers['content-type'] ?? '').split(';')[0].trim().toLowerCase()
  if (body.length && content === 'application/json') {
    let value
    try { value = JSON.parse(body.toString()) } catch { throw fail(400) }
    inspectBody(value, binding, internal, path === '/web/session/authenticate')
    if (path === '/web/session/authenticate' && (!internal || value?.params?.db !== binding.database)) throw fail()
  } else if (body.length && content === 'application/x-www-form-urlencoded') {
    for (const key of new URLSearchParams(body.toString()).keys()) if (selectors.test(key)) throw fail()
  } else if (path === '/web/session/authenticate') throw fail()
  return body
}
function statusEvidence(root, binding) {
  const route = readReleaseRoute(root, binding.tenantId, true)
  if (route.identityRevision !== binding.identityRevision) throw fail()
  const directory = join(root, 'leases', binding.tenantId)
  let leases = []
  if (existsSync(directory)) {
    if (realpathSync(directory) !== directory || !lstatSync(directory).isDirectory()) throw fail()
    leases = readdirSync(directory).filter(name => name.endsWith('.json')).map(name => {
      if (!/^[a-f0-9-]{36}\.json$/.test(name)) throw fail()
      const path = join(directory, name), info = lstatSync(path)
      if (!info.isFile() || info.isSymbolicLink() || info.size > 65536) throw fail()
      const value = JSON.parse(readFileSync(path, 'utf8'))
      if (value.tenantId !== binding.tenantId || typeof value.poolId !== 'string' || typeof value.operation !== 'string') throw fail()
      return { poolId: value.poolId, operation: value.operation }
    })
  }
  return { routeRevision: route.routeRevision, fence: route.fence, poolId: route.poolId, releaseId: route.releaseId,
    maintenance: route.state === 'maintenance' || existsSync(join(root, `${binding.tenantId}.maintenance`)), leases }
}

export function createDedicatedGuard({ bindingPath, releaseRoutesDir, proxyToken, trustedEdgeAddresses = ['127.0.0.1', '::1', '::ffff:127.0.0.1'], releaseAssetsDir, exportDownload = {} }) {
  if (typeof proxyToken !== 'string' || Buffer.byteLength(proxyToken) < 32) throw fail()
  if (!Array.isArray(trustedEdgeAddresses) || !trustedEdgeAddresses.length || trustedEdgeAddresses.some(ip => !isIP(ip))) throw fail()
  if (releaseAssetsDir !== undefined) validateAssetStore(releaseAssetsDir)
  const binding = readLocalBinding(bindingPath)
  // All startup input comes from local files. No upstream/vendor probe here.
  const initial = readReleaseRoute(releaseRoutesDir, binding.tenantId, true)
  if (initial.identityRevision !== binding.identityRevision) throw fail()
  readReleasePools(releaseRoutesDir)
  const tenant = { tenantId: binding.tenantId, registryRevision: binding.identityRevision }
  const createReleaseLease = orderedReleaseLeases()
  const serveExportDownload = createExportDownloads(exportDownload)
  /** Whether the route generation a download was admitted on still serves: a barrier or a new generation ends it. */
  const downloadStillServed = ({ poolId, routeRevision, fence }) => {
    try {
      const current = readReleaseRoute(releaseRoutesDir, binding.tenantId)
      return current.identityRevision === binding.identityRevision && current.poolId === poolId && current.routeRevision === routeRevision && current.fence === fence
    } catch { return false }
  }
  const plan = async req => {
    const hostFields = (req.rawHeaders ?? []).filter((_, index) => index % 2 === 0 && req.rawHeaders[index].toLowerCase() === 'host')
    if (hostFields.length !== 1 || req.headers.host !== binding.host) throw fail()
    const internal = equal(req.headers['x-liwan-proxy-token'], proxyToken)
    const peerTrusted = trustedEdgeAddresses.includes(req.socket.remoteAddress)
    for (const name of Object.keys(req.headers)) {
      if (privateHeader.test(name) && !forwardingHeader.test(name) && name !== 'x-liwan-csrf' && !(internal && internalNames.has(name)) && !(internal && name === UI_LOCALE_HEADER && uiLocale(req.headers[name])) && !(EXPECTED_ID_HEADERS.has(name) && expectedId(req.headers[name])) && !((peerTrusted || internal) && edgeNames.has(name))) throw fail()
    }
    if (internal && req.headers['x-liwan-tenant-revision'] !== String(binding.identityRevision)) throw fail()
    const suppliedEdge = [...edgeNames].filter(name => req.headers[name] !== undefined)
    if (suppliedEdge.length && (suppliedEdge.length !== 3 || !(peerTrusted || internal) || !isIP(req.headers['x-liwan-client-ip']) || req.headers['x-liwan-client-host'] !== binding.host || !['http', 'https'].includes(req.headers['x-liwan-client-proto']))) throw fail()
    if (typeof req.url !== 'string' || !req.url.startsWith('/') || req.url.startsWith('//') || /[\\\r\n#]/.test(req.url)) throw fail()
    const url = new URL(req.url, 'http://dedicated.invalid')
    if (url.pathname !== req.url.split('?')[0]) throw fail()
    // The integration namespace (as on the shared edge): a well-formed target keeps a bearer key and no cookie; a lookalike is refused.
    const integration = isIntegrationApiRequest(req.url)
    if (!integration && resemblesIntegrationApi(req.url)) throw fail()
    for (const key of url.searchParams.keys()) if (selectors.test(key)) throw fail()
    const method = req.method ?? 'GET'
    if (['GET', 'HEAD'].includes(method) && carriesBody(req)) throw fail()
    const status = url.pathname === '/_liwan/release-status'
    if (status && (!internal || method !== 'GET')) throw fail()
    const hasPin = pinNames.some(name => req.headers[name] !== undefined)
    if (hasPin && (!internal || !pinNames.every(name => typeof req.headers[name] === 'string'))) throw fail()
    const pin = hasPin ? { poolId: req.headers[pinNames[0]], routeRevision: Number(req.headers[pinNames[1]]), fence: Number(req.headers[pinNames[2]]) } : undefined
    if (pin && (!/^[1-9][0-9]*$/.test(req.headers[pinNames[1]]) || !/^[1-9][0-9]*$/.test(req.headers[pinNames[2]]))) throw fail()
    const path = url.pathname + url.search
    if (status) return { status: true }
    if (ODOO_SESSION_ROUTES.includes(url.pathname) && method !== 'POST') throw fail()
    const websocket = url.pathname === '/websocket'
    if (websocket && req.headers.origin !== `https://${binding.host}`) throw fail()
    // The bus is a signed-in browser's GET upgrade and nothing else (as on the shared edge): no plain request, no other method, no anonymous socket.
    if (websocket && (method !== 'GET' || String(req.headers.upgrade).toLowerCase() !== 'websocket' || !hasSession(req.headers.cookie, internal))) throw fail()
    // The shared edge's explicit list; any other Odoo prefix is refused before a lease is taken.
    const odoo = admitOdooRoute(req, url, internal)
    const lease = await createReleaseLease(releaseRoutesDir, tenant, pin, websocket ? 'ws' : 'http', internal ? req.headers['x-liwan-release-admission'] : undefined)
    const headers = cleanHeaders(req.headers)
    const download = isExportDownloadRequest(req.url)
    // A browser holds the session and device cookies under `__Host-`; the hops behind this edge keep Odoo's names. A download takes the session alone.
    headers.cookie = hopCookies(req.headers.cookie, internal).filter(value => !download || value.startsWith('session_id=')).join('; ')
    if (!headers.cookie || integration) delete headers.cookie
    // A credential passes only as an integration key, or as the AI usage report's derived bearer on the trusted hop to Odoo (as on the shared edge).
    const serviceBearer = req.headers.authorization
    const usageReport = internal && odoo && isServiceAuthorizedRequest(req.method, req.url) && typeof serviceBearer === 'string' && BEARER_KEY.test(serviceBearer)
    if (!(integration && isIntegrationBearer(req)) && !usageReport) delete headers.authorization
    if (internal && uiLocale(req.headers[UI_LOCALE_HEADER])) headers[UI_LOCALE_HEADER] = req.headers[UI_LOCALE_HEADER]
    // Validated above; Odoo gets them only on the trusted API hop, the Nuxt hop gets them from the browser.
    if (!odoo || (internal && url.pathname.startsWith('/api/v1/'))) for (const name of EXPECTED_ID_HEADERS) if (req.headers[name] !== undefined) headers[name] = req.headers[name]
    headers.host = binding.host
    headers['x-forwarded-for'] = suppliedEdge.length ? req.headers['x-liwan-client-ip'] : req.socket.remoteAddress
    headers['x-forwarded-host'] = binding.host
    headers['x-forwarded-proto'] = suppliedEdge.length ? req.headers['x-liwan-client-proto'] : 'https'
    if (!odoo) {
      // CSRF is a browser double-submit header, not a private routing selector.
      if (req.headers['x-liwan-csrf'] !== undefined) headers['x-liwan-csrf'] = req.headers['x-liwan-csrf']
      headers['x-liwan-client-ip'] = headers['x-forwarded-for']
      headers['x-liwan-client-host'] = binding.host
      headers['x-liwan-client-proto'] = headers['x-forwarded-proto']
      headers['x-liwan-proxy-token'] = proxyToken
      headers['x-liwan-tenant-revision'] = String(binding.identityRevision)
      headers['x-liwan-release-pool'] = lease.context.poolId
      headers['x-liwan-release-revision'] = String(lease.context.routeRevision)
      headers['x-liwan-release-fence'] = String(lease.context.fence)
      headers['x-liwan-release-admission'] = lease.context.admissionId
    } else if (integration) headers['x-liwan-client-ip'] = headers['x-forwarded-for']
    return { internal, odoo, websocket, download, path, headers, lease }
  }
  const server = http.createServer(async (req, res) => {
    let p
    try { p = await plan(req) } catch { res.writeHead(403, { connection: 'close' }); res.end('dedicated_boundary_rejected'); return }
    if (p.status) {
      try { res.setHeader('content-type', 'application/json'); res.end(JSON.stringify(statusEvidence(releaseRoutesDir, binding))) }
      catch { res.writeHead(503); res.end('release_status_unavailable') }
      return
    }
    // The bus is served by the upgrade handler only: a request that did not upgrade (no `Connection: upgrade`) never reaches Odoo.
    if (p.websocket) { p.lease.release(); res.writeHead(403); res.end('dedicated_boundary_rejected'); return }
    res.once('finish', p.lease.release); res.once('close', p.lease.release)
    // The lease was written off the event loop: a caller that left meanwhile has already had its `close`.
    if (res.closed || req.socket.destroyed) { p.lease.release(); return }
    if (releaseAssetsDir !== undefined && (isReleaseAssetRequest(req.url) || isReleaseAssetRequest(p.path))) {
      if (!['GET', 'HEAD'].includes(req.method)) { res.writeHead(405, { allow: 'GET, HEAD' }); res.end(); return }
      const asset = readAsset(releaseAssetsDir, req.url)
      if (!asset) { res.writeHead(404, { 'cache-control': 'no-store' }); res.end('release_asset_not_found'); return }
      if (req.headers['if-none-match'] === asset.headers.etag) { res.writeHead(304, asset.headers); res.end(); return }
      res.writeHead(200, asset.headers); res.end(req.method === 'HEAD' ? undefined : asset.body); return
    }
    if (p.download) {
      serveExportDownload(req, res, {
        tenantId: binding.tenantId, signedIn: hasSession(req.headers.cookie, p.internal), headers: p.headers, closeLease: p.lease.release,
        target: new URL(p.lease.context.wsUrl), replyHeaders: headers => browserReplyHeaders(headers, p.internal), stillServed: () => downloadStillServed(p.lease.context),
      })
      return
    }
    let body
    let releaseBody = () => {}
    // H3/radix accepts one trailing slash on these BFF routes. Bound the same aliases.
    const publicBodyLimit = !p.internal ? publicAuthBodyLimits[p.path.split('?')[0].replace(/\/$/, '')] : undefined
    // The public API body belongs to Nuxt's session-first, bounded admission.
    // Inspect it only on the authenticated return hop to Odoo.
    try {
      const streamedApi = !p.internal && p.path.startsWith('/api/v1/')
      if (!streamedApi && !['GET', 'HEAD'].includes(req.method)) releaseBody = await (p.internal ? acquireInternalBody : acquireExternalBody)(req, res)
      body = streamedApi ? null : await bodyFor(req, res, binding, p.internal, p.path.split('?')[0], publicBodyLimit)
    }
    catch (error) {
      releaseBody()
      const status = error.statusCode ?? 400
      if (status === 502) {
        if (!res.destroyed) { res.writeHead(502, { 'content-type': 'application/json', connection: 'close' }); res.end(JSON.stringify(error.data)) }
      } else if (publicBodyLimit !== undefined) {
        res.writeHead(status, { 'content-type': 'application/json', connection: 'close' })
        res.end(JSON.stringify(status === 413 ? { code: 'payload_too_large', message: 'The request body exceeds the allowed size.' } : status === 403 ? { code: 'forbidden', message: 'The request is not allowed.' } : { code: 'invalid_request', message: 'The request body is invalid.' }))
      } else { res.writeHead(status); res.end('invalid_dedicated_body') }
      return
    }
    const target = new URL(p.odoo ? p.lease.context.odooUrl : p.lease.context.webUrl)
    if (body !== null) p.headers['content-length'] = String(body.length)
    const upstream = http.request({ hostname: target.hostname, port: target.port, method: req.method, path: p.path, headers: p.headers }, reply => {
      const headers = browserReplyHeaders(reply.headers, p.internal)
      // A browser document from Nuxt gets the edge's security headers; Odoo's JSON,
      // reports and downloads do not, matching the shared guard (issue #480).
      if (!p.odoo) {
        applyDocumentHeaders(headers, p.path, { commercial: binding.commercialMode === 'saas' })
        if (p.headers['x-forwarded-proto'] !== 'https') delete headers['strict-transport-security']
      }
      res.writeHead(reply.statusCode, headers); pipeReplyReleasingLease(reply, res, p.lease.release)
    })
    upstream.once('close', releaseBody)
    // After the headers a failure also breaks the reply, and its pipe cuts the caller.
    upstream.on('error', () => { if (!res.headersSent) { res.writeHead(502); res.end('dedicated_upstream_unavailable') } })
    destroyUpstreamWhenCallerCloses(res, upstream, p.internal)
    if (body !== null) upstream.end(body); else req.pipe(upstream)
  })
  server.on('upgrade', async (req, socket, head) => {
    let p
    try { p = await plan(req); if (!p.odoo || !p.websocket) throw fail() }
    catch { p?.lease?.release(); socket.end(`HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n`); return }
    socket.once('close', p.lease.release)
    if (socket.destroyed) { p.lease.release(); return }
    const target = new URL(p.lease.context.wsUrl)
    const upstream = http.request({ hostname: target.hostname, port: target.port, method: 'GET', path: p.path,
      headers: { ...p.headers, connection: 'Upgrade', upgrade: 'websocket' } })
    upstream.on('upgrade', (reply, remote, remoteHead) => {
      socket.write(`HTTP/1.1 101 Switching Protocols\r\n${Object.entries(browserReplyHeaders(reply.headers, p.internal)).flatMap(([key, values]) => (Array.isArray(values) ? values : [values]).map(value => `${key}: ${value}\r\n`)).join('')}\r\n`)
      if (remoteHead.length) socket.write(remoteHead)
      if (head.length) remote.write(head)
      remote.pipe(socket); socket.pipe(remote)
      socket.once('close', () => remote.destroy()); remote.once('close', () => socket.destroy())
      remote.on('error', () => socket.destroy()); socket.on('error', () => remote.destroy())
    })
    upstream.on('response', reply => { socket.end(`HTTP/1.1 ${reply.statusCode} Rejected\r\nConnection: close\r\n\r\n`); reply.resume() })
    upstream.on('error', () => socket.destroy()); socket.once('close', () => upstream.destroy()); upstream.end()
  })
  return server
}
