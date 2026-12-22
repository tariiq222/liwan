import { PLATFORM_CENTER_API } from '../../shared/platformCenter'

export type PlatformCenterQueryValue = string | number | null | undefined
export type PlatformCenterQuery = Readonly<Record<string, PlatformCenterQueryValue>>

/** The browser URL of a centre route (`/workspaces`, `/workspaces/<id>/state`) with its query; empty values are left out. */
export function platformCenterUrl(path: string, query: PlatformCenterQuery = {}): string {
  const pairs = Object.entries(query).flatMap(([key, value]) => value === undefined || value === null || value === '' ? [] : [[key, String(value)] as [string, string]])
  const search = new URLSearchParams(pairs).toString()
  return `${PLATFORM_CENTER_API}${path.startsWith('/') ? path : `/${path}`}${search ? `?${search}` : ''}`
}

type ErrorEnvelope = { data?: { code?: unknown }; code?: unknown }
type FetchLikeError = { data?: ErrorEnvelope; cause?: { data?: ErrorEnvelope } }

/** The code of a failed centre call (`forbidden`, `not_found`, `invalid`, `rate_limited`, `service_unavailable`, ...), or `generic`. */
export function platformCenterErrorCode(error: unknown): string {
  const candidate = error as FetchLikeError | null
  for (const envelope of [candidate?.data, candidate?.cause?.data]) {
    const code = envelope?.data?.code ?? envelope?.code
    if (typeof code === 'string' && /^[a-z][a-z0-9_]{0,63}$/.test(code)) return code
  }
  return 'generic'
}

/** The locale key that words a failed call, from the shell file's `platformCenter.errors`; unknown codes fall back to the generic message. */
export function platformCenterErrorKey(error: unknown): string {
  const code = platformCenterErrorCode(error)
  return ['unauthorized', 'forbidden', 'tenant_read_only', 'user_read_only', 'not_found', 'invalid', 'rate_limited', 'service_unavailable'].includes(code) ? `platformCenter.errors.${code}` : 'platformCenter.errors.generic'
}
