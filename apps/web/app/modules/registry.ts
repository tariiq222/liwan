import { activeManifests, allManifests, appManifests, bellSources, manifestForPath, onAppManifestRegistered, settingsPartForPath } from './manifests'
import type { AppManifest } from './types'

const NOTIFICATION_ACCESS = 'liwan.notifications'

export type TenantIdentity = {
  role?: string
  capabilities?: readonly string[]
  modules?: readonly string[]
  entitlements?: Record<string, boolean | number | null>
  /** The tenant's own switches for optional sections (`<app>.<section>`), read client-side; a key not listed is open. */
  sections?: Readonly<Record<string, boolean>>
  platform?: {
    readable_features: readonly string[]
    writable_features: readonly string[]
    state?: string
    read_only?: boolean
    is_demo?: boolean
  }
} | null | undefined

const railFeatures = (manifest: AppManifest) => manifest.rail.map(entry => [entry.id, manifest.feature] as const)

/** Rail module id to its application feature, from the manifests (registered ones included); foundation modules carry no feature. */
export const MODULE_FEATURES: Record<string, string | null | undefined> = {
  ...Object.fromEntries(allManifests().flatMap(railFeatures)),
  home: null,
  settings: null,
}
// A manifest registered later (a layer's plugin) adds its rail modules to the same object.
onAppManifestRegistered(manifest => Object.assign(MODULE_FEATURES, Object.fromEntries(railFeatures(manifest))))

interface SubFeatureNode { children: Map<string, SubFeatureNode>; feature?: string }
interface CapabilityMetadata {
  aliases: Map<string, string>
  reads: Set<string>
  subFeatures: Record<string, string>
  prefixes: SubFeatureNode
}

function buildCapabilityMetadata(manifests: readonly AppManifest[]): CapabilityMetadata {
  const index: CapabilityMetadata = { aliases: new Map(), reads: new Set(), subFeatures: {}, prefixes: { children: new Map() } }
  for (const manifest of manifests) {
    for (const [capability, feature] of Object.entries(manifest.capabilityAliases ?? {})) {
      if (feature && !index.aliases.has(capability)) index.aliases.set(capability, feature)
    }
    for (const capability of manifest.readCapabilities ?? []) index.reads.add(capability)
    Object.assign(index.subFeatures, manifest.subFeatures ?? {})
  }
  for (const [prefix, feature] of Object.entries(index.subFeatures)) {
    let node = index.prefixes
    for (let offset = 0; offset < prefix.length; offset++) {
      const character = prefix[offset]!
      let child = node.children.get(character)
      if (!child) { child = { children: new Map() }; node.children.set(character, child) }
      node = child
    }
    node.feature = feature
  }
  return index
}

// Production declarations are static for the module lifetime, like route ownership.
// Override metadata is shared only when both the manifest and its relevant values are
// frozen. Mutable fixtures keep live scans; neither index stores identities or access answers.
const discoveredCapabilities = buildCapabilityMetadata(appManifests)
const overrideCapabilities = new WeakMap<readonly AppManifest[], CapabilityMetadata | null>()
function capabilityMetadata(): CapabilityMetadata | null {
  const manifests = activeManifests()
  if (manifests === appManifests) return discoveredCapabilities
  const cached = overrideCapabilities.get(manifests)
  if (cached !== undefined) return cached
  const immutable = manifests.every(manifest => Object.isFrozen(manifest)
    && Object.isFrozen(manifest.capabilityAliases) && Object.isFrozen(manifest.readCapabilities) && Object.isFrozen(manifest.subFeatures))
  const index = immutable ? buildCapabilityMetadata(manifests) : null
  overrideCapabilities.set(manifests, index)
  return index
}

/**
 * A capability's application feature is `<first segment>.enabled` (pmo, meetings, hr and any
 * newer application). An application manifest lists its exceptions in `capabilityAliases`
 * (chat's capability is `liwan.internal`); the foundation (`access`, `settings`, `liwan`) and the
 * customer subscription prefixes belong to no application feature.
 */
function aliasedFeature(capability: string): string | undefined {
  const index = capabilityMetadata()
  if (index) return index.aliases.get(capability)
  for (const manifest of activeManifests()) {
    const feature = manifest.capabilityAliases?.[capability]
    if (feature) return feature
  }
  return undefined
}
// Any unknown dotted prefix is gated by `<prefix>.enabled`, so a new foundation-like prefix must be added here.
const FEATURELESS_PREFIXES: ReadonlySet<string> = new Set(['access', 'settings', 'liwan', 'subscription', 'billing', 'branches', 'tenant', 'documents', 'operations', 'mail'])

/** What a new connection of the application behind `feature` needs one of; empty for an application that names nothing. */
export function connectFeatures(feature: string): readonly string[] {
  return activeManifests().find(manifest => manifest.feature === feature)?.connectFeatures ?? []
}

export function featureGateActive(identity: TenantIdentity): boolean {
  return Boolean(identity && (identity.modules || identity.entitlements || identity.platform))
}

export function featureForCapability(capability: string): string | null {
  const explicit = aliasedFeature(capability)
  if (explicit) return explicit
  const dot = capability.indexOf('.')
  if (dot < 1) return null
  const prefix = capability.slice(0, dot)
  return FEATURELESS_PREFIXES.has(prefix) ? null : `${prefix}.enabled`
}

// The actions that only read. The server serves an export as a read, so a read-only tenant still downloads its own data.
const READ_ACTIONS: ReadonlySet<string> = new Set(['read', 'export'])

export function isWriteCapability(capability: string): boolean {
  // An aliased capability (chat's `liwan.internal`) only opens its application for reading, as does one its application
  // declares in `readCapabilities` (the assistant's `ai.use`).
  const index = capabilityMetadata()
  if (index) {
    if (index.aliases.has(capability) || index.reads.has(capability)) return false
  } else {
    if (aliasedFeature(capability)) return false
    if (activeManifests().some(manifest => manifest.readCapabilities?.includes(capability))) return false
  }
  return !READ_ACTIONS.has(capability.slice(capability.lastIndexOf('.') + 1))
}

export function featureForPath(path: string): string | null {
  return (manifestForPath(path) ?? settingsPartForPath(path)?.manifest)?.feature ?? null
}

/**
 * The `subFeatures` prefixes of the active manifests, merged: a capability prefix such as
 * `hr.recruitment.` to the area feature key it needs. Applications without areas declare
 * none, so the map stays empty for them.
 */
export function declaredSubFeatures(): Record<string, string> {
  const index = capabilityMetadata()
  if (index) return { ...index.subFeatures }
  const declared: Record<string, string> = {}
  for (const manifest of activeManifests()) {
    Object.assign(declared, manifest.subFeatures ?? {})
  }
  return declared
}

/**
 * The sub-feature a capability requires, or null when no declared prefix matches it. The
 * longest matching prefix wins, so a narrower area beats a broader one.
 */
export function subFeatureForCapability(
  capability: string,
  subFeatures?: Record<string, string>,
): string | null {
  if (subFeatures === undefined) {
    const index = capabilityMetadata()
    if (index) {
      let node = index.prefixes
      let feature = node.feature ?? null
      for (let offset = 0; offset < capability.length; offset++) {
        const child = node.children.get(capability[offset]!)
        if (!child) break
        node = child
        if (node.feature !== undefined) feature = node.feature
      }
      return feature
    }
    subFeatures = declaredSubFeatures()
  }
  let matched: string | null = null
  for (const prefix of Object.keys(subFeatures)) {
    if (!capability.startsWith(prefix)) continue
    if (matched === null || prefix.length > matched.length) matched = prefix
  }
  return matched === null ? null : subFeatures[matched] ?? null
}

/**
 * A path that opens while its feature is only readable: a page of an application that declared `opensReadOnly`, or a
 * settings page declared so.
 */
export function pathOpensReadOnly(path: string): boolean {
  if (manifestForPath(path)?.opensReadOnly) return true
  const part = settingsPartForPath(path)
  return part?.page.opensReadOnly === true || part?.manifest.opensReadOnly === true
}

/**
 * An application's settings page changes its configuration, so it needs the feature writable, not only readable, unless
 * the page opens read-only. A `new`, `edit` or `access` page always writes.
 */
export function pathIsWrite(path: string): boolean {
  if (/\/(new|edit|access)(?:\/|$)/.test(path)) return true
  return settingsPartForPath(path) !== null && !pathOpensReadOnly(path)
}

/** A level a feature is asked at: readable, writable (`true`), or `included` in the tenant's policy whatever its lifecycle. */
export type FeatureLevel = boolean | 'included'
export type FeatureAccess = (key: string, level?: FeatureLevel) => boolean

export function hasFeature(identity: TenantIdentity, key: string | null, level: FeatureLevel = false): boolean {
  if (!key) return true
  if (!featureGateActive(identity)) return true
  if (level === 'included') return identity?.entitlements?.[key] === true
  const platform = identity?.platform
  if (platform) {
    const list = level ? platform.writable_features : platform.readable_features
    return list.includes(key)
  }
  return identity?.entitlements?.[key] === true
}

/** Modules whose effect the server takes from the policy alone: switched off, an unpaid or expired tenant loses them too. */
const POLICY_DECIDED_MODULES: ReadonlySet<string> = new Set(['inbox.team'])

/**
 * Whether a module of an application is on. One switched off stays readable, so it is told apart by the write level; a
 * tenant that may write nothing of the application keeps its modules as they are. A policy-decided module is off only
 * while the policy has the application without it.
 */
export function moduleOpen(features: FeatureAccess, key: string, application: string | null): boolean {
  if (!features(key)) return false
  const level = POLICY_DECIDED_MODULES.has(key) ? 'included' : true
  return features(key, level) || (application !== null && !features(application, level))
}

/**
 * Whether the tenant has switched an optional section on: a section its settings never listed (or that has not loaded
 * yet) is open, because the server enforces the switch on every route and this only decides what the screen offers.
 */
export function sectionOpen(identity: TenantIdentity, key: string | null | undefined): boolean {
  return !key || identity?.sections?.[key] !== false
}

/**
 * The gate of one capability at one level: the application feature, and the matched area
 * sub-feature when the capability declares one — both at the same read/write level, so a
 * read-only tenant keeps reads open and closes writes of both keys.
 */
export function capabilityAllowed(
  identity: TenantIdentity,
  capability: string,
  write: boolean,
  subFeatures?: Record<string, string>,
): boolean {
  if (write && identity?.platform?.read_only && /^(documents|operations)\./.test(capability)) return false
  return hasFeature(identity, featureForCapability(capability), write)
    && hasFeature(identity, subFeatureForCapability(capability, subFeatures), write)
}

export function canUse(identity: TenantIdentity, capability: string, write = false): boolean {
  if (capability === NOTIFICATION_ACCESS) {
    // The bell opens through one application (or the platform) that both grants a bell capability and has its feature on.
    return bellSources().some(source => source.capabilities.some(key => identity?.capabilities?.includes(key))
      && hasFeature(identity, source.feature))
  }
  return capabilityAllowed(identity, capability, write || isWriteCapability(capability))
}
