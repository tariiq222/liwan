import type { PoolClient } from 'pg'

type Queryable = Pick<PoolClient, 'query'>

/** What a release grants: the modules, the features and the digest the tenant must report back. */
export type ReleaseEntitlement = { modules: unknown; features: Record<string, unknown>; digest: string; compiler_version: unknown }
export type ReleaseSource = 'billing'
/** One immutable `entitlement_releases` row. */
export type Release = {
  id: string; control_tenant_id: string; seq: number; source: ReleaseSource; revision_id: string; base_revision_id: string | null
  entitlement: ReleaseEntitlement; authorized: boolean; applied_at: Date | null; created_at: Date
}

const asRelease = (row: Record<string, any>): Release => ({ ...row, seq: Number(row.seq) } as Release)

export async function releaseOf(client: Queryable, id: string): Promise<Release | undefined> {
  const row = (await client.query('SELECT * FROM entitlement_releases WHERE id=$1', [id])).rows[0]
  return row ? asRelease(row) : undefined
}

/** The release the tenant runs now, or undefined before its first delivery. */
export async function appliedRelease(client: Queryable, tenantId: string): Promise<Release | undefined> {
  const row = (await client.query(`SELECT r.* FROM entitlement_state s JOIN entitlement_releases r ON r.id=s.applied_release_id
    WHERE s.control_tenant_id=$1`, [tenantId])).rows[0]
  return row ? asRelease(row) : undefined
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
