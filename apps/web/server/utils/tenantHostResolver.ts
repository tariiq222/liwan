// Exact host resolution shared by the request boundary and registry validation.
// Registry authority is server-side only; never construct targets from a request.
export type TenantHostTarget = {
  host: string
  tenantId: string
  database: string
  filestore: string
  enabled: boolean
  /** The workspace is being or has been deleted: always disabled, and a backup capture refuses it. Absent in older snapshots, which means not retired. */
  retired?: boolean
  registryRevision: number
}

export type ResolvedTenantHost = Pick<TenantHostTarget, 'tenantId' | 'database' | 'filestore' | 'registryRevision'>

const hostPattern = /^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/
const tenantPattern = /^[a-z][a-z0-9_-]{0,62}$/
const resourcePattern = /^[a-z][a-z0-9_]{0,62}$/

// The only hosts the separate restore registry may carry: the control plane's `realRestoreHost`,
// `r<approval uuid without dashes>.restore.<domain suffix>`. The edge uses the shape to decide which
// requests a broken restore registry may still deny, without ever touching a tenant host.
const restoreHostPattern = /^r[0-9a-f]{32}\.restore\.[a-z0-9-]+(?:\.[a-z0-9-]+)+$/

export function isRestoreHost(host: unknown): boolean {
  return typeof host === 'string' && restoreHostPattern.test(host.toLowerCase())
}

// A demo workspace: one random 12-hex id binds its host, tenant id, database and filestore. Demo hosts live in the
// separate demo registry, and only a request for a host of this shape ever reads it.
const demoHostPattern = /^demo-([a-f0-9]{12})\.[a-z0-9-]+(?:\.[a-z0-9-]+)+$/

export function isDemoHost(host: unknown): boolean {
  return typeof host === 'string' && demoHostPattern.test(host.toLowerCase())
}

/** Whether a binding is a demo workspace: the same 12 hex in all four names, so no paying tenant's binding ever is. */
export function isDemoTarget(target: Partial<Pick<TenantHostTarget, 'host' | 'tenantId' | 'database' | 'filestore'>>): boolean {
  const id = demoHostPattern.exec(target.host?.toLowerCase() ?? '')?.[1]
  return id !== undefined && target.tenantId === `demo_${id}` && target.database === `liwan_demo_${id}` && target.filestore === target.database
}

function canonicalHost(value: unknown): string {
  if (typeof value !== 'string' || !/^[\x00-\x7F]*$/.test(value)) throw new Error('tenant_host_unavailable')
  const name = value.toLowerCase()
  if (hostPattern.exec(name)?.[0] !== name) throw new Error('tenant_host_unavailable')
  return name
}

/** Resolve a trusted, already-sanitized request Host against a complete registry snapshot. */
export function resolveTenantHost(host: unknown, targets: readonly TenantHostTarget[]): ResolvedTenantHost {
  const requested = canonicalHost(host)
  const hosts = new Set<string>()
  const tenants = new Set<string>()
  const databases = new Set<string>()
  const filestores = new Set<string>()
  let selected: TenantHostTarget | undefined
  if (!Array.isArray(targets) || targets.length === 0) throw new Error('tenant_host_unavailable')
  for (const target of targets) {
    if (!target || typeof target !== 'object' || typeof target.enabled !== 'boolean' || !Number.isSafeInteger(target.registryRevision) || target.registryRevision < 1 ||
        typeof target.tenantId !== 'string' || typeof target.database !== 'string' || typeof target.filestore !== 'string' ||
        !tenantPattern.test(target.tenantId) || !resourcePattern.test(target.database) || !resourcePattern.test(target.filestore)) throw new Error('tenant_registry_invalid')
    const name = canonicalHost(target.host)
    if (hosts.has(name) || tenants.has(target.tenantId) || databases.has(target.database) || filestores.has(target.filestore)) throw new Error('tenant_registry_invalid')
    hosts.add(name)
    tenants.add(target.tenantId)
    databases.add(target.database)
    filestores.add(target.filestore)
    if (name === requested) selected = target
  }
  if (!selected?.enabled) throw new Error('tenant_host_unavailable')
  return { tenantId: selected.tenantId, database: selected.database, filestore: selected.filestore, registryRevision: selected.registryRevision }
}
