import type { H3Event } from 'h3'
import { MeSchema, type Me } from '@liwan/contracts'
import { tenantTransport } from './tenantTransport'

/** The signed-in user behind the request's session cookie, read from `/api/v1/me`; a refusal says whether the session is not valid or could not be checked. */
export async function readSessionMe(event: H3Event, odooUrl: string, tenantBound: boolean): Promise<{ me: Me; failure?: undefined } | { me?: undefined; failure: 'unauthorized' | 'unavailable' }> {
  let raw: unknown
  try {
    if (tenantBound || process.env.LIWAN_RELEASE_ROUTES_DIR) {
      const response = await tenantTransport(event, odooUrl, '/api/v1/me')
      if (!response.ok) throw Object.assign(new Error('actor_unavailable'), { statusCode: response.status })
      raw = await response.json()
    } else raw = await $fetch(`${odooUrl}/api/v1/me`, { headers: { cookie: getHeader(event, 'cookie') ?? '' }, redirect: 'error', signal: AbortSignal.timeout(5000) })
  } catch (cause: unknown) {
    const error = cause as { statusCode?: number; response?: { status?: number } }
    const status = Number(error?.statusCode ?? error?.response?.status)
    return { failure: status === 401 || status === 403 ? 'unauthorized' : 'unavailable' }
  }
  const parsed = MeSchema.safeParse(raw)
  return parsed.success ? { me: parsed.data } : { failure: 'unauthorized' }
}
