import type { PoolClient } from 'pg'

type Queryable = Pick<PoolClient, 'query'>

/** What a release grants: the modules, the features and the digest the tenant must report back. */
export type ReleaseEntitlement = { modules: unknown; features: Record<string, unknown>; digest: string; compiler_version: unknown }
export type ReleaseSource = 'billing' | 'billing_source' | 'manual'
/** One immutable `entitlement_releases` row. */
export type Release = {
  id: string; control_tenant_id: string; source: ReleaseSource; revision_id: string
  entitlement: ReleaseEntitlement; authorized: boolean; applied_at: Date | null; created_at: Date
}

export async function releaseOf(client: Queryable, id: string): Promise<Release | undefined> {
  return (await client.query('SELECT * FROM entitlement_releases WHERE id=$1', [id])).rows[0] as Release | undefined
}

/**
 * Records that the tenant confirmed the release: the first time it is applied it becomes the tenant's applied release
 * (the latest application wins). A replay of an applied release changes nothing. Runs in the transaction that marks the
 * delivery job verified; a source may already have recorded the same values.
 */
export async function markApplied(client: Queryable, id: string): Promise<void> {
  const release = (await client.query('UPDATE entitlement_releases SET applied_at=now() WHERE id=$1 AND applied_at IS NULL RETURNING control_tenant_id', [id])).rows[0]
  if (release) await client.query('UPDATE entitlement_state SET applied_release_id=$2 WHERE control_tenant_id=$1', [release.control_tenant_id, id])
  else if (!(await releaseOf(client, id))) throw new Error('entitlement_release_missing')
}

/** Advances the tenant's coverage fence and returns the new value; every expiry push carries it. */
export async function bumpCoverageRevision(client: Queryable, tenantId: string): Promise<number> {
  const row = (await client.query('UPDATE entitlement_state SET coverage_revision=coverage_revision+1 WHERE control_tenant_id=$1 RETURNING coverage_revision', [tenantId])).rows[0]
  if (!row) throw new Error('entitlement_state_missing')
  return Number(row.coverage_revision)
}

/** The customer that owns the tenant, or undefined when none does. */
export async function customerOfTenant(client: Queryable, tenantId: string): Promise<string | undefined> {
  return (await client.query('SELECT id FROM customers WHERE tenant_id=$1', [tenantId])).rows[0]?.id
}

/** Records a release a source authorizes for its tenant (authorized, not applied). Its `created_at` orders it after every earlier one, also inside one transaction. */
export async function insertRelease(client: Queryable, release: { id: string; tenantId: string; source: ReleaseSource; revisionId: string; entitlement: ReleaseEntitlement }): Promise<void> {
  await client.query('INSERT INTO entitlement_releases(id,control_tenant_id,source,revision_id,entitlement,authorized,created_at) VALUES($1,$2,$3,$4,$5,true,clock_timestamp())',
    [release.id, release.tenantId, release.source, release.revisionId, release.entitlement])
}

/** Withdraws the source's releases of the tenant that are authorized and not applied, except the ids in `keep`; returns their ids. */
export async function revokeUnapplied(client: Queryable, tenantId: string, source: ReleaseSource, keep: readonly string[] = []): Promise<string[]> {
  const rows = (await client.query('UPDATE entitlement_releases SET authorized=false WHERE control_tenant_id=$1 AND source=$2 AND applied_at IS NULL AND authorized AND id<>ALL($3::uuid[]) RETURNING id', [tenantId, source, keep])).rows
  return rows.map(row => row.id as string)
}

/** The source's newest release of the tenant (by `created_at`, then id), whatever its state. */
export async function newestRelease(client: Queryable, tenantId: string, source: ReleaseSource): Promise<Release | undefined> {
  return (await client.query('SELECT * FROM entitlement_releases WHERE control_tenant_id=$1 AND source=$2 ORDER BY created_at DESC,id DESC LIMIT 1', [tenantId, source])).rows[0] as Release | undefined
}

/** The revision of the tenant's applied release, or null before its first delivery. */
export async function appliedRevision(client: Queryable, tenantId: string): Promise<string | null> {
  return (await client.query('SELECT a.revision_id FROM entitlement_state s JOIN entitlement_releases a ON a.id=s.applied_release_id WHERE s.control_tenant_id=$1', [tenantId])).rows[0]?.revision_id ?? null
}
