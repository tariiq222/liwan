import { assertPublicMutationOrigin, pickCheckBody } from '../../utils/invitation-accept'
import { customerControlBase, invitationClientHeaders } from '../../utils/customer-commercial'
import { boundedTenantBody, withTenantBody } from '../../utils/tenantTransport'

// Public, read-only pre-check for the invitation page. An unknown, malformed, expired, used or revoked token
// always gives {usable:false} and nothing else, so it reveals nothing accept would not; a usable token may carry
// mode ('founder' | 'invite') and has_setup_draft. A failed check is 503 and the page shows the form anyway.
// Never log or echo the token.
export default defineEventHandler(async (event) => {
  const config = useRuntimeConfig(event) as { customerCommercialPublicOrigin?: string; customerCommercialControlUrl?: string; customerCommercialIssuer?: string; customerCommercialServiceKey?: string }
  setResponseHeader(event, 'cache-control', 'no-store')
  assertPublicMutationOrigin(event, config)
  const base = customerControlBase(config)
  // Bound chunked uploads before parsing, separately from the effect's own deadline.
  const raw = await withTenantBody(event, 'public', () => boundedTenantBody(event, 2 * 1024))
  let parsed: unknown
  try { parsed = JSON.parse(raw?.toString('utf8') ?? '') } catch { parsed = null }
  const body = pickCheckBody(parsed)
  if (!body) return { usable: false }
  try {
    const target = new URL('/v1/invitations/check', base)
    const response = await $fetch<{ usable?: unknown; mode?: unknown; has_setup_draft?: unknown }>(target.toString(), {
      method: 'POST', body: JSON.stringify(body), headers: { ...invitationClientHeaders(event, config, target), 'content-type': 'application/json', accept: 'application/json' },
      redirect: 'error', signal: AbortSignal.timeout(10000),
    })
    if (response?.usable !== true) return { usable: false }
    return {
      usable: true,
      ...(response.mode === 'founder' || response.mode === 'invite' ? { mode: response.mode } : {}),
      ...(response.has_setup_draft === true ? { has_setup_draft: true } : {}),
    }
  } catch {
    throw createError({ statusCode: 503, data: { code: 'unavailable', message: 'Service unavailable' } })
  }
})
