import { CommercialError, compileEntitlements, ModuleChoiceError } from '@liwan/commercial-contracts/server'
import { latestPublishedRelease } from '../commercial/catalog-releases.js'
import type { ReleaseEntitlement } from '../entitlements/store.js'
import { storageCreditMb } from './credits.js'
import type { BillingSourceMapping, LineChoice, MappedLines, Queryable } from './mapping.js'

/**
 * The modules chosen per application: the union of its lines' options. An application none of whose lines carries options has no
 * entry and is granted whole. Lines of one application that disagree on carrying them are refused, because the whole
 * application and a part of it cannot both be what was sold; so is a choice on a line that buys no application.
 */
function chosenModules(lines: readonly LineChoice[]): Map<string, string[]> {
  const chosen = new Map<string, string[]>()
  for (const { app, options } of lines) {
    if (app === null) {
      if (options?.length) throw new ModuleChoiceError('module_choice_without_app', { feature: options[0] })
    } else if (options) chosen.set(app, [...chosen.get(app) ?? [], ...options])
  }
  for (const { app, options } of lines) if (app !== null && !options && chosen.has(app)) throw new ModuleChoiceError('module_choice_mixed', { app })
  return chosen
}

/**
 * The entitlement of the mapped lines: the base plus the lines plus the storage credited by paid packs, compiled against the
 * latest published catalog release by the commercial compiler (never copied). A `CommercialError` means the mapping and the
 * catalog disagree (an unknown application, a dependency, the users cap, a missing platform limit), or that the modules chosen on
 * the lines cannot be granted as chosen (`ModuleChoiceError`): the caller holds the subscription and the team fixes the cause.
 */
export async function compileRelease(client: Queryable, mapping: BillingSourceMapping, mapped: MappedLines, tenantId: string): Promise<ReleaseEntitlement> {
  const release = await latestPublishedRelease(client)
  if (!release) throw new CommercialError('catalog_release_missing')
  const compiled = compileEntitlements({
    release, apps: mapped.apps, modules: chosenModules(mapped.choices),
    quantities: { users: mapped.users, storage_mb: mapped.storageMb + Number(await storageCreditMb(client, tenantId)), extra_branches: mapped.extraBranches },
    limits: mapping.platform_limits,
  })
  return { modules: compiled.modules, features: compiled.features, digest: compiled.digest, compiler_version: compiled.compiler_version }
}
