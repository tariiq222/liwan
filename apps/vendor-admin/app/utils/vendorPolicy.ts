export type VendorFeatureValue = boolean | number | null
export type VendorFeatureKind = 'boolean' | 'limit'

export interface VendorFeatureDefinition {
  key: string
  parent?: string
  requires?: readonly string[]
}

export interface VendorCatalogTierLike {
  features?: readonly string[]
  feature_modules?: Readonly<Record<string, { parent?: string; requires?: readonly string[] }>>
}

/** Extracts boolean feature definitions (key, parent, requires) from catalog tiers. */
export function catalogFeatureDefinitions(tiers: readonly VendorCatalogTierLike[] | undefined): VendorFeatureDefinition[] {
  const byKey = new Map<string, VendorFeatureDefinition>()
  for (const tier of tiers ?? []) {
    const modules = tier.feature_modules ?? {}
    for (const raw of tier.features ?? []) {
      const match = /^boolean:(.+)$/.exec(raw)
      if (!match) continue
      const key = match[1]!
      const meta = modules[key]
      byKey.set(key, {
        key,
        ...(meta?.parent ? { parent: meta.parent } : {}),
        ...(meta?.requires?.length ? { requires: [...meta.requires] } : {}),
      })
    }
    for (const [key, meta] of Object.entries(modules)) {
      if (byKey.has(key)) continue
      byKey.set(key, {
        key,
        ...(meta.parent ? { parent: meta.parent } : {}),
        ...(meta.requires?.length ? { requires: [...meta.requires] } : {}),
      })
    }
  }
  return [...byKey.values()]
}

/**
 * Applies a boolean feature toggle with transitive dependency cascading from the catalog definitions:
 * turning a key ON also turns on its `parent` and every key it `requires`; turning a key OFF also
 * turns off every defined key that names it as `parent` or in `requires`. Keys outside the definitions
 * are left untouched.
 */
export function toggleVendorFeature<V>(
  edits: Readonly<Record<string, V>>,
  key: string,
  enabled: boolean,
  definitions: readonly VendorFeatureDefinition[],
): Record<string, V | boolean> {
  const next: Record<string, V | boolean> = { ...edits, [key]: enabled }
  if (enabled) {
    const byKey = new Map(definitions.map(def => [def.key, def]))
    const queue = [key]
    const visited = new Set<string>(queue)
    for (const current of queue) {
      const def = byKey.get(current)
      if (!def) continue
      const deps = [...(def.parent ? [def.parent] : []), ...(def.requires ?? [])]
      for (const dep of deps) {
        if (visited.has(dep)) continue
        visited.add(dep)
        next[dep] = true
        queue.push(dep)
      }
    }
    return next
  }
  const dependents = new Map<string, string[]>()
  const link = (target: string, dependent: string) => {
    const list = dependents.get(target)
    if (list) list.push(dependent)
    else dependents.set(target, [dependent])
  }
  for (const def of definitions) {
    if (def.parent) link(def.parent, def.key)
    for (const req of def.requires ?? []) link(req, def.key)
  }
  const queue = [key]
  const visited = new Set<string>(queue)
  for (const current of queue) {
    for (const dep of dependents.get(current) ?? []) {
      if (visited.has(dep)) continue
      visited.add(dep)
      if (Object.hasOwn(next, dep)) next[dep] = false
      queue.push(dep)
    }
  }
  return next
}

/** Nuxt numeric inputs emit numbers; empty inputs emit an empty string. */
export function buildVendorPolicy(
  fields: ReadonlyArray<readonly [string, VendorFeatureKind]>,
  current: Record<string, VendorFeatureValue>,
  edits: Record<string, boolean | number | string>,
): Record<string, VendorFeatureValue> {
  const features = { ...current }
  for (const [key, kind] of fields) {
    const value = edits[key]
    if (kind === 'boolean') {
      features[key] = value === true
      continue
    }
    if (value === '' || (typeof value === 'string' && !value.trim())) {
      features[key] = null
      continue
    }
    const limit = typeof value === 'number' ? value : typeof value === 'string' ? Number(value) : NaN
    if (!Number.isSafeInteger(limit) || limit < 0) throw new Error('Invalid feature limit')
    features[key] = limit
  }
  return features
}
