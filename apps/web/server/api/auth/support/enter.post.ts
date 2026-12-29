import { appendResponseHeader, createError, defineEventHandler, getHeader, sendRedirect, setResponseHeader, type H3Event } from 'h3'
import { tenantRequest } from '../../../utils/tenantRequest'
import { isDemoHost, isRestoreHost } from '../../../utils/tenantHostResolver'
import { boundedTenantBody, tenantTransport, withTenantBody } from '../../../utils/tenantTransport'

// A 2048-character base64url ticket may be percent-encoded by the form sender.
const MAX_TOKEN = 2048
const MAX_FORM_BODY = 6 + 3 * MAX_TOKEN
const ENTRY_PATH = '/api/v1/auth/support/enter'
const refused = () => createError({ statusCode: 403, message: 'support_entry_refused', data: { code: 'support_entry_refused' } })

function assertHandoff(event: H3Event) {
  const configured = process.env.LIWAN_SUPPORT_BROWSER_ORIGIN ?? ''
  let origin: URL
  try { origin = new URL(configured) } catch { throw refused() }
  if (origin.protocol !== 'https:' || origin.origin !== configured || origin.username || origin.password
      || getHeader(event, 'origin') !== configured || process.env.LIWAN_TENANCY_MODE !== 'shared'
      || event.method !== 'POST' || event.node.req.url?.includes('?')
      // Lax customer cookies must accompany this navigation so an existing login is visible.
      // A cross-site custom-domain handoff could hide that cookie and overwrite the customer's session.
      || !['same-origin', 'same-site'].includes(getHeader(event, 'sec-fetch-site') ?? '')
      || getHeader(event, 'sec-fetch-mode') !== 'navigate' || getHeader(event, 'sec-fetch-dest') !== 'document'
      || !/^application\/x-www-form-urlencoded(?:\s*;\s*charset=utf-8)?$/i.test(getHeader(event, 'content-type') ?? '')) throw refused()
  // Even an empty or invalid customer session is never replaced by a support visit.
  if ((getHeader(event, 'cookie') ?? '').split(';').some(part => part.split('=', 1)[0]?.trim() === 'session_id')) throw refused()
  const tenant = tenantRequest(event)
  const host = getHeader(event, 'host') ?? ''
  if (!tenant || tenant.host !== host || isDemoHost(host) || isRestoreHost(host)
      || !/^[a-z0-9.-]+$/.test(host) || new URL(`https://${host}`).host !== host) throw refused()
}

async function handoffToken(event: H3Event): Promise<string> {
  const bytes = await boundedTenantBody(event, MAX_FORM_BODY)
  // Exactly one named field: no query, duplicates, extra parameters or malformed percent encoding.
  const raw = bytes?.toString('utf8') ?? ''
  if (!raw.startsWith('token=') || raw.includes('&')) throw refused()
  let token: string
  try { token = decodeURIComponent(raw.slice(6).replace(/\+/g, ' ')) } catch { throw refused() }
  const parts = token.split('.')
  if (token.length > MAX_TOKEN || /[^A-Za-z0-9_.-]/.test(token) || parts.length !== 3
      || parts.some(part => !part) || parts[0]!.length > 32) throw refused()
  return token
}

/** Keep only one native, host-only session. The trusted shared HTTPS boundary owns
 * Secure; the internal Odoo socket may be HTTP. Reissue a browser-session cookie,
 * without inheriting domain, expiry, extension or duplicate-attribute surprises. */
function sessionCookie(headers: Headers): string {
  const cookies = headers.getSetCookie()
  if (cookies.length !== 1) throw refused()
  const [pair, ...attributes] = cookies[0]!.split(';').map(part => part.trim())
  // Shared auth cookies must be the guard's signed tenant envelope, never a native Odoo sid.
  // The browser-facing guard verifies its signature and tenant binding before issuing it.
  const match = /^session_id=([A-Za-z0-9_-]+\.[A-Za-z0-9_-]{43})$/.exec(pair ?? '')
  if (!match || match[1]!.length > 2048) throw refused()
  const values = new Map<string, string>()
  for (const attribute of attributes) {
    const at = attribute.indexOf('=')
    const name = (at < 0 ? attribute : attribute.slice(0, at)).toLowerCase()
    const value = at < 0 ? '' : attribute.slice(at + 1)
    if (!name || values.has(name) || !['secure', 'httponly', 'path', 'samesite', 'expires', 'max-age'].includes(name)) throw refused()
    values.set(name, value)
  }
  if (!values.has('httponly') || values.get('httponly') !== '' || values.get('path') !== '/'
      || (values.has('secure') && values.get('secure') !== '')
      || (values.has('samesite') && values.get('samesite')?.toLowerCase() !== 'lax')
      || (values.has('max-age') && (!/^[1-9][0-9]*$/.test(values.get('max-age')!) || !Number.isSafeInteger(Number(values.get('max-age')))))
      || (values.has('expires') && !(Date.parse(values.get('expires')!) > Date.now()))) throw refused()
  return `session_id=${match[1]}; Secure; HttpOnly; Path=/; SameSite=Lax`
}

export default defineEventHandler(async (event) => {
  setResponseHeader(event, 'cache-control', 'no-store')
  setResponseHeader(event, 'referrer-policy', 'no-referrer')
  try {
    assertHandoff(event)
    return await withTenantBody(event, 'public', async () => {
      const token = await handoffToken(event)
      const { odooUrl } = useRuntimeConfig(event)
      const upstream = await tenantTransport(event, odooUrl, ENTRY_PATH, {
        method: 'POST', body: JSON.stringify({ token }), supportEntry: true,
      })
      if (upstream.status !== 200) throw refused()
      const answer: unknown = await upstream.json()
      if (!answer || typeof answer !== 'object' || Array.isArray(answer) || Object.keys(answer).length !== 1
          || (answer as Record<string, unknown>).ok !== true) throw refused()
      const cookie = sessionCookie(upstream.headers)
      // A registry change while the upstream ran also invalidates the handoff.
      assertHandoff(event)
      appendResponseHeader(event, 'set-cookie', cookie)
      return sendRedirect(event, '/', 303)
    })
  } catch { throw refused() }
})
