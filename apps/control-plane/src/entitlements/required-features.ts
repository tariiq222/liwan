import type { CatalogApplication } from '@liwan/commercial-contracts'

/**
 * The features with every one that an open feature needs: its parent and what it requires, by the given applications (the
 * latest published release). The tenant refuses a set that opens a feature without them, and an entitlement compiled on a
 * release that predates one of them does not name it. Only a feature the map does not name is opened. One it names as
 * closed is a choice nobody may override, so that set is refused before it is sent, under the tenant effect's own code.
 */
export function completeRequiredFeatures<V>(features: Record<string, V>, applications: CatalogApplication[]): Record<string, V | true> {
  const needs = new Map(applications.flatMap(app => app.features).map(feature =>
    [feature.key, feature.parent ? [feature.parent, ...feature.requires] : feature.requires]))
  const completed: Record<string, V | true> = { ...features }
  const open = Object.keys(features).filter(key => features[key] === true)
  // A feature opened here joins `open`, so what it needs in turn is opened too.
  for (const key of open) for (const needed of needs.get(key) ?? []) {
    if (completed[needed] === true) continue
    if (Object.hasOwn(completed, needed)) throw Error('features_invalid')
    completed[needed] = true
    open.push(needed)
  }
  return completed
}
