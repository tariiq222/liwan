import type { CatalogApplication } from '@liwan/commercial-contracts'
import { isModuleFeature } from '@liwan/commercial-contracts/server'
import type { SubscriptionSnapshot } from '../events/catalogue.js'
import { CatalogGateError } from '../commercial/catalog-gate.js'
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

/** The published applications that have a boolean the candidate's application of the same id does not have. A boolean that becomes a module stays one. */
function applicationsLosingBooleans(published: readonly CatalogApplication[], candidate: readonly CatalogApplication[]): Set<string> {
  return new Set(published.filter(({ id, features }) => {
    const kept = new Set(candidate.find(app => app.id === id)?.features.filter(feature => feature.kind === 'boolean').map(feature => feature.key))
    return features.some(feature => feature.kind === 'boolean' && !kept.has(feature.key))
  }).map(({ id }) => id))
}

/** The subscriptions with a line of one of the applications, whatever its options say. */
function subscriptionsOf(applications: ReadonlySet<string>, stored: readonly StoredChoices[]): string[] {
  return stored.filter(({ choices }) => choices.some(({ app }) => app !== null && applications.has(app))).map(({ subscriptionId }) => subscriptionId)
}

type StoredLines = { id: string; lines: SubscriptionSnapshot['lines'] }

/** The lines of every stored subscription that has not ended. */
async function storedLines(client: Queryable): Promise<StoredLines[]> {
  return (await client.query("SELECT subscription_id::text AS id,snapshot->'lines' AS lines FROM billing_source_subscriptions WHERE status <> 'ended' ORDER BY subscription_id")).rows
}

/**
 * Refuses, inside the transaction that creates it, a release that closes a capability a stored subscription runs with: one that
 * takes a boolean away from an application the subscription has a line of (the twin of rule 2 of `assertCatalogCompatible`), or
 * one that turns a base boolean into a module its lines have not listed. `published` is the newest release, which the tenants are
 * compiled against, empty while there is none. Without a mapping no line has an application, so a release that needs the stored
 * lines judged is refused as a configuration fault: any line for a removal, one with options for a module.
 */
export async function assertReleaseCompatible(client: Queryable, published: readonly CatalogApplication[], candidate: readonly CatalogApplication[], mapping: BillingSourceMapping | undefined): Promise<void> {
  const losing = applicationsLosingBooleans(published, candidate)
  if (!losing.size && !newlyDeclared(published, candidate).length) return
  const rows = await storedLines(client)
  if (!mapping) {
    if (losing.size ? rows.length : rows.some(({ lines }) => lines.some(line => line.options))) throw new MappingMissingError()
    return
  }
  const stored = rows.map(({ id, lines }) => ({ subscriptionId: id, choices: mapLines(mapping, lines).mapped.choices }))
  const affected = subscriptionsOf(losing, stored)
  if (affected.length) throw new CatalogGateError('catalog_feature_removed', affected.length)
  const [first, ...rest] = blockedModules(published, candidate, stored)
  if (first) throw new ModuleDeclarationError([first, ...rest])
}
