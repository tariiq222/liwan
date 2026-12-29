import { PLATFORM_BELL } from './platformBell'
import type { AppBellKind, AppManifest, AppSettingsPage, AppSettingsPart } from './types'

// Relative imports only: vitest runs these modules directly, without the `@/` alias.
const discovered = import.meta.glob<{ default: AppManifest }>('./*/manifest.ts', { eager: true })

const minOrder = (manifest: AppManifest) => Math.min(...manifest.rail.map(entry => entry.order), Number.MAX_SAFE_INTEGER)
const byRail = (list: readonly AppManifest[]): readonly AppManifest[] =>
  [...list].sort((a, b) => minOrder(a) - minOrder(b) || a.id.localeCompare(b.id))

/** Every application manifest under `modules/<app>/manifest.ts`, in rail order. */
export const appManifests: readonly AppManifest[] = byRail(Object.values(discovered).map(module => module.default))

type SettingsOwner = { manifest: AppManifest; page: AppSettingsPage; part: AppSettingsPart }
interface RouteIndex {
  manifests: Map<string, { manifest: AppManifest; order: number }>
  settings: Map<string, SettingsOwner>
}

// Route ownership changes only when a layer registers a manifest, so the index is rebuilt there and never on a
// lookup. Access decisions are deliberately absent: callers still read live capabilities and grants.
let routesInForce = buildRouteIndex(appManifests)
// One array until the next registration: destination caches are keyed by its identity.
let manifestsInForce: readonly AppManifest[] = appManifests
let override: readonly AppManifest[] | null = null
let overrideRoutes: RouteIndex | null = null
const registrationListeners: Array<(manifest: AppManifest) => void> = []

/** The discovered manifests plus the ones a layer registered, in rail order. */
export function allManifests(): readonly AppManifest[] {
  return manifestsInForce
}

/**
 * Seam for a Nuxt layer that adds an application to this build: the layer's plugin registers its manifest once, before the
 * first navigation; registering the same id again does nothing. An id or rail id an application already declares, or a route
 * prefix that is, contains or sits inside a claimed one, throws, so a layer can never shadow an application.
 */
export function registerAppManifest(manifest: AppManifest): void {
  const taken = new Set(appManifests.flatMap(item => [item.id, ...item.rail.map(entry => entry.id)]))
  if (!taken.has(manifest.id) && manifestsInForce.some(item => item.id === manifest.id)) return
  const claimed = manifestsInForce.flatMap(item => item.routePrefixes)
  const clash = [manifest.id, ...manifest.rail.map(entry => entry.id)].find(id => taken.has(id))
    ?? manifest.routePrefixes.find(prefix => claimed.some(other => owns(prefix, other) || owns(other, prefix)))
  if (clash) throw new Error(`registerAppManifest: ${clash} is already declared by an application`)
  manifestsInForce = byRail([...manifestsInForce, manifest])
  routesInForce = buildRouteIndex(manifestsInForce)
  for (const listener of registrationListeners) listener(manifest)
}

/** Subscribes to every manifest registered from now on; the registry keeps its derived maps in step with it. */
export function onAppManifestRegistered(listener: (manifest: AppManifest) => void): void {
  registrationListeners.push(listener)
}

/** Test seam: forget the registered manifests (and nothing else). */
export function resetRegisteredManifestsForTests(): void {
  manifestsInForce = appManifests
  routesInForce = buildRouteIndex(appManifests)
}

/** Manifests in force: the discovered and registered ones, or the list a test installed with `withManifests`. */
export function activeManifests(): readonly AppManifest[] {
  return override ?? allManifests()
}

/** One declaration of bell kinds: the application's feature gates it (null for the platform), `capabilities` open the bell. */
export interface BellSource { feature: string | null; capabilities: readonly string[]; kinds: readonly AppBellKind[] }

/** The bell declarations of the active applications, then the platform's own. */
export function bellSources(): BellSource[] {
  const apps = activeManifests().flatMap(manifest => manifest.bell
    ? [{ feature: manifest.feature, capabilities: manifest.bell.capabilities, kinds: manifest.bell.kinds ?? [] }]
    : [])
  return [...apps, { feature: null, ...PLATFORM_BELL }]
}

/** Test seam: run `fn` with `list` as the manifests in force (sync or async), then restore. Throws if an override is already active (no nesting, no concurrent async use). */
export function withManifests<T>(list: readonly AppManifest[], fn: () => T): T {
  if (override) throw new Error('withManifests cannot be nested or run concurrently: a manifest override is already active')
  const previous = override
  const manifests = byRail(list)
  // Mutable fixtures retain their original live-scan semantics. Immutable fixtures
  // exercise the production index without freezing or copying consumer-owned data.
  const routes = immutableRouteMetadata(manifests) ? buildRouteIndex(manifests) : null
  override = manifests
  overrideRoutes = routes
  let restored = false
  const restore = () => { if (!restored) { restored = true; override = previous; overrideRoutes = null } }
  try {
    const result = fn()
    if (result && typeof (result as { then?: unknown }).then === 'function') {
      return (result as unknown as Promise<unknown>).finally(restore) as unknown as T
    }
    restore()
    return result
  } catch (error) {
    restore()
    throw error
  }
}

function claims(manifest: AppManifest, path: string): boolean {
  return manifest.routePrefixes.some(prefix => path === prefix || path.startsWith(`${prefix}/`))
}

/** The manifest whose route prefixes claim `path`, or null for foundation paths. */
export function manifestForPath(path: string): AppManifest | null {
  const pathname = path.split(/[?#]/, 1)[0] ?? path
  const index = override ? overrideRoutes : routesInForce
  if (index) {
    let match: { manifest: AppManifest; order: number } | undefined
    walkScopes(pathname, scope => {
      const candidate = index.manifests.get(scope)
      if (candidate && (!match || candidate.order < match.order)) match = candidate
    })
    return match?.manifest ?? null
  }
  return activeManifests().find(manifest => claims(manifest, pathname)) ?? null
}

const owns = (scope: string, pathname: string) => pathname === scope || pathname.startsWith(`${scope}/`)

/** The path prefix a part owns when it is not an anchor on its page's own path. */
export function settingsPartScope(part: AppSettingsPart): string | undefined {
  return part.within ?? part.to
}

function immutableRouteMetadata(list: readonly AppManifest[]): boolean {
  return list.every(manifest => Object.isFrozen(manifest) && Object.isFrozen(manifest.routePrefixes)
    && (!manifest.settings || (Object.isFrozen(manifest.settings) && Object.isFrozen(manifest.settings.parts)
      && manifest.settings.parts.every(part => Object.isFrozen(part)))))
}

function buildRouteIndex(list: readonly AppManifest[]): RouteIndex {
  const index: RouteIndex = { manifests: new Map(), settings: new Map() }
  list.forEach((manifest, order) => {
    for (const prefix of manifest.routePrefixes) {
      if (!index.manifests.has(prefix)) index.manifests.set(prefix, { manifest, order })
    }
    const page = manifest.settings
    if (!page) return
    const add = (scope: string, part: AppSettingsPart) => {
      if (!index.settings.has(scope)) index.settings.set(scope, { manifest, page, part })
    }
    add(page.to, page.parts[0]!)
    for (const part of page.parts) {
      const scope = settingsPartScope(part)
      if (scope) add(scope, part)
    }
  })
  return index
}

/** Visit only exact path boundaries, longest first, including the empty prefix. */
function walkScopes(pathname: string, visit: (scope: string) => void): void {
  let end = pathname.length
  while (true) {
    visit(pathname.slice(0, end))
    end = pathname.lastIndexOf('/', end - 1)
    if (end < 0) return
    if (end === 0) { visit(''); return }
  }
}

/**
 * The application, settings page and part that own `path`, or null. A part owns the paths under its own scope
 * (`within`, else `to`); every other path under the page's `to` belongs to the page's first part. The most specific
 * scope wins, so a part's full page beats the base page.
 */
export function settingsPartForPath(path: string): SettingsOwner | null {
  const pathname = path.split(/[?#]/, 1)[0] ?? path
  const index = override ? overrideRoutes : routesInForce
  if (index) {
    let match: SettingsOwner | undefined
    walkScopes(pathname, scope => { match ??= index.settings.get(scope) })
    return match ? { ...match } : null
  }
  let match: SettingsOwner | null = null
  let specificity = -1
  const consider = (manifest: AppManifest, page: AppSettingsPage, part: AppSettingsPart, scope: string) => {
    if (owns(scope, pathname) && scope.length > specificity) { match = { manifest, page, part }; specificity = scope.length }
  }
  for (const manifest of activeManifests()) {
    const page = manifest.settings
    if (!page) continue
    consider(manifest, page, page.parts[0]!, page.to)
    for (const part of page.parts) {
      const scope = settingsPartScope(part)
      if (scope) consider(manifest, page, part, scope)
    }
  }
  return match
}
