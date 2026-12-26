import type { H3Event } from 'h3'
import { MeSchema, type Me } from '@liwan/contracts'
import { requireRequestSession } from './apiSessionAdmission'
import { tenantTransport } from './tenantTransport'

type SessionFailure = 'unauthorized' | 'demo_expired' | 'unavailable'

/** Why `/api/v1/me` refused, from its status and the `code` of its body. */
function sessionFailure(status: number, code: unknown): SessionFailure {
  if (status === 403 && code === 'demo_expired') return 'demo_expired'
  return status === 401 || status === 403 ? 'unauthorized' : 'unavailable'
}

/** The signed-in user behind the request's session cookie, read from `/api/v1/me` once the session is admitted (a refused admission is thrown); a refusal of that read says whether the session is not valid, belongs to an expired demo or could not be checked. */
export async function readSessionMe(event: H3Event, odooUrl: string, tenantBound: boolean): Promise<{ me: Me; failure?: undefined } | { me?: undefined; failure: SessionFailure }> {
  await requireRequestSession(event)
  let raw: unknown
  try {
    if (tenantBound || process.env.LIWAN_RELEASE_ROUTES_DIR) {
      const response = await tenantTransport(event, odooUrl, '/api/v1/me')
      if (!response.ok) return { failure: sessionFailure(response.status, (await response.json().catch(() => null) as { code?: unknown } | null)?.code) }
      raw = await response.json()
    } else raw = await $fetch(`${odooUrl}/api/v1/me`, { headers: { cookie: getHeader(event, 'cookie') ?? '' }, redirect: 'error', signal: AbortSignal.timeout(5000) })
  } catch (cause: unknown) {
    const error = cause as { statusCode?: number; response?: { status?: number }; data?: { code?: unknown } }
    return { failure: sessionFailure(Number(error?.statusCode ?? error?.response?.status), error?.data?.code) }
  }
  const parsed = MeSchema.safeParse(raw)
  return parsed.success ? { me: parsed.data } : { failure: 'unauthorized' }
}
