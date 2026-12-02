import { workspaceSlugShapeOk } from '../../utils/workspaceSlug'

const SAFE_SLUG = /^[a-z0-9-]+$/
const IPV4 = /^\d+\.\d+\.\d+\.\d+$/

function normalizeHost(hostname: string): string {
  return hostname.trim().toLowerCase().replace(/\.$/, '')
}

function isLocalOrIp(host: string): boolean {
  return !host || host === 'localhost' || IPV4.test(host) || host.includes(':')
}

/**
 * The workspace domain suffix derived from the common public host (served on `/register` and `/find-workspace`).
 * Strips only an explicit `app.` prefix (`app.liwan.example` → `.liwan.example`, `app.staging.liwan.test` → `.staging.liwan.test`,
 * `app.liwan.com.test` → `.liwan.com.test`) so multi-label ccTLD apex domains like `liwan.com.test` keep their full apex
 * (`.liwan.com.test`). Returns `null` when no hosted domain is present (e.g. `localhost` or an IP address).
 */
export function workspaceSuffixFromHost(hostname: string): string | null {
  const host = normalizeHost(hostname)
  if (isLocalOrIp(host) || !host.includes('.')) return null
  if (host.startsWith('app.') && host.slice(4).includes('.')) return `.${host.slice(4)}`
  return `.${host}`
}

/**
 * Direct sign-in URL for a visitor who already knows their workspace slug on `/find-workspace`.
 * Strictly validates the slug and derives the target host from the current request URL;
 * returns `null` if the slug is invalid or no hosted domain is available.
 */
export function workspaceLoginUrl(rawSlug: string, currentUrl: Pick<URL, 'protocol' | 'hostname' | 'port'>): string | null {
  const slug = rawSlug.trim().toLowerCase()
  if (!SAFE_SLUG.test(slug) || !workspaceSlugShapeOk(slug)) return null
  const suffix = workspaceSuffixFromHost(currentUrl.hostname)
  if (!suffix) return null
  const protocol = currentUrl.protocol === 'http:' ? 'http:' : 'https:'
  const port = currentUrl.port ? `:${currentUrl.port}` : ''
  return `${protocol}//${slug}${suffix}${port}/login`
}

/**
 * Build the `/find-workspace` URL from the configured `customerCommercialPublicOrigin`.
 * Accepts only valid `http:` or `https:` origins; returns `null` when absent or malformed.
 */
export function findWorkspaceUrlFromOrigin(origin: string | null | undefined): string | null {
  const trimmed = origin?.trim()
  if (!trimmed) return null
  let parsed: URL
  try {
    parsed = new URL(trimmed)
  } catch {
    return null
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null
  return new URL('/find-workspace', parsed.origin).toString()
}
