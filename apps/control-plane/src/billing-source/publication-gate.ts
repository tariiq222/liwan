import type { CatalogApplication } from '@liwan/commercial-contracts'
import { isModuleFeature } from '@liwan/commercial-contracts/server'
import type { SubscriptionSnapshot } from '../events/catalogue.js'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import { mapLines, optionsByApp, type BillingSourceMapping, type LineChoice, type Queryable } from './mapping.js'

const REFUSAL = 'module_declaration_blocked'

/** What one stored subscription that has not ended chose, line by line. */
export type StoredChoices = { subscriptionId: string; choices: readonly LineChoice[] }
/** A base boolean the candidate declares as a module, and the subscriptions that would lose it. */
export type BlockedModule = { app: string; feature: string; subscriptions: string[] }

/** The candidate release closes a capability some subscriptions run with. The detail names the first module, the issues and the message every one. */
export class ModuleDeclarationError extends CommercialHttpError {
  constructor(blocked: readonly [BlockedModule, ...BlockedModule[]]) {
    const [{ app, feature, subscriptions }] = blocked
    super(REFUSAL, 422, undefined, blocked.map(module => ({ code: REFUSAL, field: module.feature, affected_count: module.subscriptions.length })),
      { app, feature, subscriptions: String(subscriptions.length) })
    this.name = 'ModuleDeclarationError'
    this.message = `${REFUSAL}: ${blocked.map(module => `${module.feature} of ${module.app} is missing from the options of ${module.subscriptions.length} subscription(s)`).join('; ')}`
  }
}

/**
 * Stored lines carry options and this process has no mapping to read them with. A 409 and not a 5xx: the vendor console masks
 * every 5xx of the control plane, and the team has to read this one.
 */
export class MappingMissingError extends CommercialHttpError {
  constructor() {
    super('billing_source_mapping_missing', 409)
    this.name = 'MappingMissingError'
    this.message = 'LIWAN_BILLING_SOURCE_MAPPING is not configured: the module options of the stored subscriptions cannot be checked'
  }
}

/** The base booleans of each published application that the candidate's application of the same id has as modules. */
function newlyDeclared(published: readonly CatalogApplication[], candidate: readonly CatalogApplication[]): { app: string; feature: string }[] {
  return published.flatMap(({ id, features }) => {
    const modules = new Set(candidate.find(app => app.id === id)?.features.filter(isModuleFeature).map(feature => feature.key))
    return features.filter(feature => feature.kind === 'boolean' && !isModuleFeature(feature) && modules.has(feature.key)).map(({ key }) => ({ app: id, feature: key }))
  })
}

/**
 * The modules the candidate declares too early, each with the subscriptions whose next compile would close it: their lines of the application carry options, and the union of those options (what the compiler grants) leaves the
 * key out. Lines that all come without options are granted whole, so they block nothing.
 */
export function blockedModules(published: readonly CatalogApplication[], candidate: readonly CatalogApplication[], stored: readonly StoredChoices[]): BlockedModule[] {
  const chosen = stored.map(({ subscriptionId, choices }) => ({ subscriptionId, options: optionsByApp(choices) }))
  return newlyDeclared(published, candidate)
    .map(({ app, feature }) => ({
      app, feature,
      subscriptions: chosen.filter(({ options }) => options.has(app) && !options.get(app)!.includes(feature)).map(({ subscriptionId }) => subscriptionId),
    }))
    .filter(({ subscriptions }) => subscriptions.length > 0)
}

type StoredLines = { id: string; lines: SubscriptionSnapshot['lines'] }

/**
 * Refuses, inside the transaction that creates it, a release that turns a base boolean into a module some stored line has not
 * listed. `published` is the newest release, which the tenants are compiled against, empty while there is none. Without a
 * mapping no line has an application, so stored options cannot be judged and the release is refused as a configuration fault.
 */
export async function assertModulesListed(client: Queryable, published: readonly CatalogApplication[], candidate: readonly CatalogApplication[], mapping: BillingSourceMapping | undefined): Promise<void> {
  if (!newlyDeclared(published, candidate).length) return
  const rows: StoredLines[] = (await client.query("SELECT subscription_id::text AS id,snapshot->'lines' AS lines FROM billing_source_subscriptions WHERE status <> 'ended' ORDER BY subscription_id")).rows
  if (!mapping) {
    if (rows.some(({ lines }) => lines.some(line => line.options))) throw new MappingMissingError()
    return
  }
  const [first, ...rest] = blockedModules(published, candidate, rows.map(({ id, lines }) => ({ subscriptionId: id, choices: mapLines(mapping, lines).mapped.choices })))
  if (first) throw new ModuleDeclarationError([first, ...rest])
}
