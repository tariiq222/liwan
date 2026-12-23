import { CommercialError, compileEntitlements } from '@liwan/commercial-contracts/server'
import { latestPublishedRelease } from '../commercial/catalog-releases.js'
import type { ReleaseEntitlement } from '../entitlements/store.js'
import { storageCreditMb } from './credits.js'
import type { BillingSourceMapping, MappedLines, Queryable } from './mapping.js'

/**
 * The entitlement of the mapped lines: the base plus the lines plus the storage credited by paid packs, compiled against the
 * latest published catalog release by the commercial compiler (never copied). A `CommercialError` means the mapping and the
 * catalog disagree (an unknown application, a dependency, the users cap, a missing platform limit): the caller holds the
 * subscription and the team fixes the mapping.
 */
export async function compileRelease(client: Queryable, mapping: BillingSourceMapping, mapped: MappedLines, tenantId: string): Promise<ReleaseEntitlement> {
  const release = await latestPublishedRelease(client)
  if (!release) throw new CommercialError('catalog_release_missing')
  const compiled = compileEntitlements({
    release, apps: mapped.apps,
    quantities: { users: mapped.users, storage_mb: mapped.storageMb + Number(await storageCreditMb(client, tenantId)), extra_branches: mapped.extraBranches },
    limits: mapping.platform_limits,
  })
  return { modules: compiled.modules, features: compiled.features, digest: compiled.digest, compiler_version: compiled.compiler_version }
}
