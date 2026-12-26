import type { CatalogApplication } from '@liwan/commercial-contracts'
import { isModuleFeature } from '@liwan/commercial-contracts/server'
import type { SubscriptionSnapshot } from '../events/catalogue.js'
import { CatalogGateError } from '../commercial/catalog-gate.js'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import { mapLines, optionsByApp, type BillingSourceMapping, type LineChoice, type Queryable } from './mapping.js'

const REFUSAL = 'module_declaration_blocked'
const REMOVED = 'catalog_feature_removed'

/** What one stored subscription that has not ended chose, line by line. */
export type StoredChoices = { subscriptionId: string; choices: readonly LineChoice[] }
/** A base boolean the candidate declares as a module, and the subscriptions that would lose it. */
export type BlockedModule = { app: string; feature: string; subscriptions: string[] }
/** A boolean the candidate removes from an application, and the subscriptions that would lose it; `included` when every subscription has the application. */
export type BlockedRemoval = BlockedModule & { included: boolean }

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
 * The release needs the stored lines judged and this process has no mapping to read them with. A 409 and not a 5xx: the vendor console masks
 * every 5xx of the control plane, and the team has to read this one.
 */
export class MappingMissingError extends CommercialHttpError {
  constructor() {
    super('billing_source_mapping_missing', 409)
    this.name = 'MappingMissingError'
    this.message = 'LIWAN_BILLING_SOURCE_MAPPING is not configured: the stored subscriptions cannot be checked against the release'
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

/** Each boolean of a published application that the candidate's application of the same id does not have as a boolean. One that becomes a module stays one. */
function removedBooleans(published: readonly CatalogApplication[], candidate: readonly CatalogApplication[]): { app: string; feature: string; included: boolean }[] {
  return published.flatMap(({ id, features, selectable }) => {
    const kept = new Set(candidate.find(app => app.id === id)?.features.filter(feature => feature.kind === 'boolean').map(feature => feature.key))
    return features.filter(feature => feature.kind === 'boolean' && !kept.has(feature.key)).map(({ key }) => ({ app: id, feature: key, included: !selectable }))
  })
}

/**
 * The booleans the candidate removes from an application, each with the subscriptions that would lose it, whatever their options
 * say: those with a line of the application, and every one when the application is not selectable, which the compiler includes for all.
 */
export function blockedRemovals(published: readonly CatalogApplication[], candidate: readonly CatalogApplication[], stored: readonly StoredChoices[]): BlockedRemoval[] {
  return removedBooleans(published, candidate)
    .map(removed => ({ ...removed, subscriptions: stored.filter(({ choices }) => removed.included || choices.some(({ app }) => app === removed.app)).map(({ subscriptionId }) => subscriptionId) }))
    .filter(({ subscriptions }) => subscriptions.length > 0)
}

/** The refusal of rule 2 of `assertCatalogCompatible`, with a message that names every removed key. */
function removalError(blocked: readonly BlockedRemoval[]): CatalogGateError {
  const named = blocked.map(({ app, feature, included, subscriptions }) => `${feature} of ${app} is ${included ? 'included for every subscription, now' : 'used by'} ${subscriptions.length} subscription(s)`)
  return new CatalogGateError(REMOVED, new Set(blocked.flatMap(({ subscriptions }) => subscriptions)).size, undefined, `${REMOVED}: ${named.join('; ')}`)
}

type StoredLines = { id: string; lines: SubscriptionSnapshot['lines'] }

/** The lines of every stored subscription that has not ended. */
async function storedLines(client: Queryable): Promise<StoredLines[]> {
  return (await client.query("SELECT subscription_id::text AS id,snapshot->'lines' AS lines FROM billing_source_subscriptions WHERE status <> 'ended' ORDER BY subscription_id")).rows
}

/**
 * Refuses, inside the transaction that creates it, a release that closes a capability a stored subscription runs with: one that
 * takes a boolean away from an application the subscription has (the twin of rule 2 of `assertCatalogCompatible`), or one that
 * turns a base boolean into a module its lines have not listed. The removal is judged first. `published` is the newest release,
 * which the tenants are compiled against, empty while there is none. Without a mapping no line has an application, so only a
 * removal from an included application can be judged; any other release that needs the lines is refused as a configuration
 * fault: any stored line for a removal, one with options for a module.
 */
export async function assertReleaseCompatible(client: Queryable, published: readonly CatalogApplication[], candidate: readonly CatalogApplication[], mapping: BillingSourceMapping | undefined): Promise<void> {
  const removes = removedBooleans(published, candidate).length > 0
  if (!removes && !newlyDeclared(published, candidate).length) return
  const rows = await storedLines(client)
  const stored = rows.map(({ id, lines }) => ({ subscriptionId: id, choices: mapping ? mapLines(mapping, lines).mapped.choices : [] }))
  const removals = blockedRemovals(published, candidate, stored)
  if (removals.length) throw removalError(removals)
  if (!mapping) {
    if (removes ? rows.length : rows.some(({ lines }) => lines.some(line => line.options))) throw new MappingMissingError()
    return
  }
  const [first, ...rest] = blockedModules(published, candidate, stored)
  if (first) throw new ModuleDeclarationError([first, ...rest])
}
