import type { CapacityMap, CatalogRelease } from '@liwan/commercial-contracts'
import { CommercialError, compileEntitlements, DERIVED_LIMIT_KEYS, isModuleFeature, LimitChoiceError, ModuleChoiceError } from '@liwan/commercial-contracts/server'
import { latestPublishedRelease } from '../commercial/catalog-releases.js'
import type { ReleaseEntitlement } from '../entitlements/store.js'
import { storageCreditMb } from './credits.js'
import { optionsByApp, type BillingSourceMapping, type LineChoice, type MappedLines, type Queryable } from './mapping.js'

/**
 * The modules chosen per application (`optionsByApp`). Lines of one application that disagree on carrying them are refused, because the whole
 * application and a part of it cannot both be what was sold; so is a choice on a line that buys no application.
 */
function chosenModules(lines: readonly LineChoice[]): Map<string, string[]> {
  for (const { app, options } of lines) if (app === null && options?.length) throw new ModuleChoiceError('module_choice_without_app', { feature: options[0] })
  const chosen = optionsByApp(lines)
  for (const { app, options } of lines) if (app !== null && !options && chosen.has(app)) throw new ModuleChoiceError('module_choice_mixed', { app })
  return chosen
}

/**
 * The limits set on the lines, each proven to be a limit of the application its line buys. Checked here because the compiler
 * accepts any platform limit among its limits: unchecked, a line could change what the mapping sets for the platform.
 */
export function lineLimits(release: CatalogRelease, lines: readonly LineChoice[]): CapacityMap {
  const set: CapacityMap = {}
  const hasLimit = (app: CatalogRelease['applications'][number], key: string) => app.features.some(f => f.kind === 'limit' && f.key === key)
  for (const { app, limits } of lines) for (const [feature, value] of Object.entries(limits ?? {})) {
    if (app === null) throw new LimitChoiceError('limit_without_app', { feature })
    if (DERIVED_LIMIT_KEYS.has(feature)) throw new LimitChoiceError('limit_derived', { app, feature })
    if (!release.applications.some(a => a.id === app && hasLimit(a, feature)))
      throw new LimitChoiceError(release.applications.some(a => hasLimit(a, feature)) ? 'limit_of_other_app' : 'limit_unknown', { app, feature })
    if (Object.hasOwn(set, feature) && set[feature] !== value) throw new LimitChoiceError('limit_conflict', { app, feature })
    set[feature] = value
  }
  return set
}

/**
 * Refuses to open, for an application whose lines carry no options, a module the applied release of this source names closed.
 * The signal proves that the tenant runs with that key closed while its parent is open, not that a choice was made: against one
 * catalog only a choice does that, but a later catalog that moves a key of an application the customer never bought under one
 * they own whole gives the same picture, and that customer is held too (the safe side: nothing opens, the issue names the key).
 * This is the receiver's side of a permanent rule of the contract: once a line carries options it always does, and the sender refuses to clear them.
 */
function assertChoiceKept(release: CatalogRelease, apps: readonly string[], chosen: ReadonlyMap<string, string[]>, applied: ReleaseEntitlement | undefined): void {
  if (!applied) return
  for (const app of release.applications) {
    if (!apps.includes(app.id) || chosen.has(app.id)) continue
    // The parent open and the module closed: when a parent is itself a closed module, that one is found under its own parent.
    const closed = app.features.find(f => isModuleFeature(f) && applied.features[f.parent!] === true && applied.features[f.key] === false)
    if (closed) throw new ModuleChoiceError('module_choice_withdrawn', { app: app.id, feature: closed.key })
  }
}

/**
 * The entitlement of the mapped lines: the base plus the lines plus the storage credited by paid packs, compiled against the
 * latest published catalog release by the commercial compiler (never copied). A `CommercialError` means the mapping and the
 * catalog disagree (an unknown application, a dependency, the users cap, a missing platform limit), or that the modules chosen on
 * the lines cannot be granted as chosen (`ModuleChoiceError`) or a limit set on one cannot be applied (`LimitChoiceError`):
 * the caller holds the subscription and the team fixes the cause.
 * `applied` is what the tenant runs from this source, undefined before its first delivery or while another source's release runs.
 */
export async function compileRelease(client: Queryable, mapping: BillingSourceMapping, mapped: MappedLines, tenantId: string, applied: ReleaseEntitlement | undefined): Promise<ReleaseEntitlement> {
  const release = await latestPublishedRelease(client)
  if (!release) throw new CommercialError('catalog_release_missing')
  const modules = chosenModules(mapped.choices)
  assertChoiceKept(release, mapped.apps, modules, applied)
  const compiled = compileEntitlements({
    release, apps: mapped.apps, modules,
    quantities: { users: mapped.users, storage_mb: mapped.storageMb + Number(await storageCreditMb(client, tenantId)), extra_branches: mapped.extraBranches },
    limits: { ...mapping.platform_limits, ...lineLimits(release, mapped.choices) },
  })
  return { modules: compiled.modules, features: compiled.features, digest: compiled.digest, compiler_version: compiled.compiler_version }
}
