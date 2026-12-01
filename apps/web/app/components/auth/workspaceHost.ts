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
 * The workspace domain suffix derived from the current public host.
 * `app.liwan.example` → `.liwan.example`, `app.staging.liwan.test` → `.staging.liwan.test`,
 * and `null` when no hosted domain is present (e.g. `localhost` or an IP address).
 */
export function workspaceSuffixFromHost(hostname: string): string | null {
  const host = normalizeHost(hostname)
  if (isLocalOrIp(host) || !host.includes('.')) return null
  if (host.startsWith('app.') && host.slice(4).includes('.')) return `.${host.slice(4)}`
  const labels = host.split('.')
  if (labels.length >= 3) return `.${labels.slice(1).join('.')}`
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
 * Link from a tenant `/login` page back to the common host's `/find-workspace` page (SaaS mode only).
 * On `acme.liwan.example` → `https://app.liwan.example/find-workspace`; on `localhost` or `app.*` → `/find-workspace`.
 */
export function findWorkspaceUrl(currentUrl: Pick<URL, 'protocol' | 'hostname' | 'port'>): string {
  const host = normalizeHost(currentUrl.hostname)
  if (isLocalOrIp(host)) return '/find-workspace'
  const labels = host.split('.')
  if (labels.length < 3 || labels[0] === 'app') return '/find-workspace'
  const protocol = currentUrl.protocol === 'http:' ? 'http:' : 'https:'
  const port = currentUrl.port ? `:${currentUrl.port}` : ''
  return `${protocol}//app.${labels.slice(1).join('.')}${port}/find-workspace`
}
