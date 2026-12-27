import type { RouteLocationRaw } from 'vue-router'
// Relative imports: this module is unit-tested directly under plain vitest.
import { canReach, canReachPath, type AccessIdentity } from '../../utils/accessPolicy'
import { normalizedPath } from '../../utils/routePath'
import { appCommands } from '../../modules/surfaces'
import type { AppCommand, AppSearchRow } from '../../modules/types'
import { CHORD_START_KEY } from '@liwan/ui/app/composables/shortcuts/keymap'
import type { NavItem } from './shellModules'
import { settingsActiveGroup, settingsPageForPath } from './settingsSections'
import type { ShellRailModel } from './sidebarModel'
import type { ShellNavigationItem, ShellNavigationLink, ShellRailItem } from '@liwan/ui/app/types/shell'

interface ShortcutHelpEntry { id: string; labelKey: string; kbds: readonly string[] }
/** The fixed rows of the `?` help view in reading order; a `G` row per visible go key follows (paletteModel.helpItems). */
export const SHORTCUT_HELP: readonly ShortcutHelpEntry[] = [
  { id: 'palette', labelKey: 'shortcuts.palette', kbds: ['meta', 'K'] },
  { id: 'search', labelKey: 'shortcuts.search', kbds: ['/'] },
  { id: 'create', labelKey: 'shortcuts.create', kbds: ['C'] },
  { id: 'go', labelKey: 'shortcuts.go', kbds: ['G'] },
  { id: 'rows', labelKey: 'shortcuts.rows', kbds: ['J', 'K'] },
  { id: 'open', labelKey: 'shortcuts.open', kbds: ['enter'] },
  { id: 'escape', labelKey: 'shortcuts.escape', kbds: ['escape'] },
  { id: 'help', labelKey: 'shortcuts.help', kbds: ['?'] },
]

/** Rows one search section shows; UCommandPalette cuts every group at `fuse.resultLimit` (default 12). */
export const PALETTE_SECTION_LIMIT = 5

/**
 * The palette's per-group cut. UCommandPalette slices *every* group — including the non-search ones — at
 * `fuse.resultLimit`, so this must clear the largest group it can hold before the user types: the `?` help view is
 * SHORTCUT_HELP plus one `G` row per visible go key, and the command list grows with the applications. A limit
 * derived from PALETTE_SECTION_LIMIT (it was 8) silently dropped the whole `G` shortcut table and half the
 * applications, and the «اختصارات لوحة المفاتيح» command at the end of the action list.
 */
export const PALETTE_RESULT_LIMIT = 40

export type PaletteItemAction =
  | { kind: 'shortcuts' }
  | { kind: 'retry'; section: string }
  | { kind: 'none' }

/** One palette row before the component adds its `onSelect`. */
export interface PaletteItem {
  id: string
  label: string
  /** A second line after the label (the account's tax number, the invoice's party). */
  suffix?: string
  icon?: string
  app?: string
  current?: boolean
  to?: RouteLocationRaw
  kbds?: string[]
  /** The key hint is decoration: hidden from assistive tech so the option's name stays its label. */
  kbdsHidden?: boolean
  loading?: boolean
  disabled?: boolean
  /** Not a link: the palette runs it and stays open. */
  action?: PaletteItemAction
}
export interface PaletteGroup { id: string; label: string; items: PaletteItem[]; ignoreFilter?: boolean }
/** One manifest search provider as the palette renders it (from useAppSearch). */
export interface PaletteSearchSection {
  id: string
  label: string
  icon: string
  rows: readonly AppSearchRow[]
  waiting: boolean
  error: boolean
  hasNext: boolean
  /** The provider's translated `truncatedKey` when it capped its response, else null. */
  notice: string | null
}

/** Current route snapshot used to mark the palette's active destination. */
export interface PaletteCurrentLocation {
  path: string
  query?: Record<string, unknown>
  hash?: string
  activePart?: string | null
}

function normalizeAnchor(hash: string | null | undefined): string {
  const raw = (hash ?? '').replace(/^#/, '').trim()
  if (!raw) return ''
  try { return decodeURIComponent(raw) } catch { return raw }
}

function normalizeQueryValues(value: unknown): string[] | null {
  if (value === undefined) return null
  const entries = (Array.isArray(value) ? value : [value])
    .filter(entry => entry !== undefined)
    .map(entry => (entry === null ? '' : String(entry)))
  return entries.length ? entries : null
}

function parsePaletteTarget(to: PaletteItem['to']): { path: string; query: Map<string, string[]>; hash: string } | null {
  if (!to) return null
  const rawPath = typeof to === 'string'
    ? to
    : (typeof to === 'object' && 'path' in to && typeof to.path === 'string' ? to.path : '')
  if (!rawPath.trim()) return null

  const hashIndex = rawPath.indexOf('#')
  const embeddedHash = hashIndex >= 0 ? rawPath.slice(hashIndex + 1) : ''
  const withoutHash = hashIndex >= 0 ? rawPath.slice(0, hashIndex) : rawPath
  const queryIndex = withoutHash.indexOf('?')
  const pathname = queryIndex >= 0 ? withoutHash.slice(0, queryIndex) : withoutHash
  const embeddedQuery = queryIndex >= 0 ? withoutHash.slice(queryIndex + 1) : ''
  if (!pathname.trim()) return null

  const query = new Map<string, string[]>()
  if (embeddedQuery) {
    const params = new URLSearchParams(embeddedQuery)
    for (const key of new Set(params.keys())) {
      if (key === 'returnTo') continue
      query.set(key, params.getAll(key))
    }
  }
  if (typeof to === 'object' && 'query' in to && to.query && typeof to.query === 'object') {
    for (const [key, value] of Object.entries(to.query)) {
      if (key === 'returnTo') continue
      const normalized = normalizeQueryValues(value)
      if (normalized) query.set(key, normalized)
    }
  }
  const objectHash = typeof to === 'object' && 'hash' in to && typeof to.hash === 'string' ? to.hash : ''
  return {
    path: normalizedPath(pathname),
    query,
    hash: normalizeAnchor(objectHash || embeddedHash),
  }
}

function effectiveQueryValue(key: string, current: PaletteCurrentLocation, activeAnchor: string): unknown {
  if (key === 'tab') {
    const page = settingsPageForPath(current.path)
    if ((page?.groups?.length ?? 0) > 1 && normalizedPath(page!.to) === normalizedPath(current.path)) {
      const tab = settingsActiveGroup(page!.groups!, activeAnchor ? `#${activeAnchor}` : '', current.query?.tab)
      if (tab !== null) return tab
    }
  }
  return current.query?.[key]
}

/**
 * How specifically a palette destination matches the current location: 0 when it does not match,
 * else 1 for the normalized pathname plus 1 per matched query key (ignoring `returnTo`) and 1 for
 * a matched `#hash` anchor. For grouped settings pages, the effective `tab` follows `settingsActiveGroup`.
 */
export function paletteTargetSpecificity(to: PaletteItem['to'], current: PaletteCurrentLocation): number {
  const target = parsePaletteTarget(to)
  if (!target || target.path !== normalizedPath(current.path)) return 0
  const activeAnchor = normalizeAnchor(current.activePart) || normalizeAnchor(current.hash)
  for (const [key, expected] of target.query) {
    const actual = normalizeQueryValues(effectiveQueryValue(key, current, activeAnchor))
    if (!actual || actual.length !== expected.length || expected.some((value, index) => actual[index] !== value)) return 0
  }
  if (target.hash && activeAnchor !== target.hash) return 0
  return 1 + target.query.size + (target.hash ? 1 : 0)
}

/**
 * Whether a palette destination matches the current location: normalized pathname, every query
 * parameter specified by the destination (ignoring `returnTo`), and its `#hash` anchor when present.
 */
export function isCurrentPaletteTarget(to: PaletteItem['to'], current: PaletteCurrentLocation): boolean {
  return paletteTargetSpecificity(to, current) > 0
}

/**
 * Marks `current` across all palette groups, suppressing lower-specificity matches on the same
 * normalized path whenever a more specific filtered or anchored destination matches it.
 * Explicit `current: false` items stay false, and active sub-path section items stay true; active
 * same-path section items contribute their specificity (even when `sections` is hidden during a
 * search query) and yield when a strictly more specific destination on that same path matches.
 */
export function markCurrentPaletteGroups(
  groups: PaletteGroup[],
  current: PaletteCurrentLocation,
  application?: ShellNavigationItem | null,
): PaletteGroup[] {
  const currentPath = normalizedPath(current.path)
  const maxByPath = new Map<string, number>()

  const itemSpecificity = (item: PaletteItem): { path: string; spec: number } | null => {
    if (item.action) return null
    const parsed = parsePaletteTarget(item.to)
    if (!parsed) return null
    if (item.current === false) return { path: parsed.path, spec: 0 }
    const matched = paletteTargetSpecificity(item.to, current)
    if (item.current === true) {
      const explicit = parsed.path === currentPath ? 1 + parsed.query.size + (parsed.hash ? 1 : 0) : 0
      return { path: parsed.path, spec: Math.max(matched, explicit) }
    }
    return { path: parsed.path, spec: matched }
  }

  const record = (item: PaletteItem) => {
    const entry = itemSpecificity(item)
    if (entry && entry.spec > (maxByPath.get(entry.path) ?? 0)) maxByPath.set(entry.path, entry.spec)
  }

  for (const group of groups) {
    for (const item of group.items) record(item)
  }
  for (const item of application?.sections.flatMap(section => sectionItems(section.items)) ?? []) record(item)

  return groups.map(group => ({
    ...group,
    items: group.items.map(item => {
      if (item.action) return { ...item, current: false }
      if (item.current === false) return item
      const entry = itemSpecificity(item)
      const best = entry ? (maxByPath.get(entry.path) ?? 0) : 0
      if (item.current === true) {
        return entry && entry.spec > 0 && best > entry.spec ? { ...item, current: false } : item
      }
      return { ...item, current: !!entry && entry.spec > 0 && entry.spec === best }
    }),
  }))
}

/** Every go key that is malformed, reserved or declared twice, as readable findings; empty when consistent. */
export function goKeyProblems(items: readonly Pick<NavItem, 'to' | 'goKey'>[]): string[] {
  const problems: string[] = []
  const owners = new Map<string, string[]>()
  for (const item of items) {
    if (item.goKey === undefined) continue
    if (!/^[a-z]$/.test(item.goKey)) problems.push(`${item.to}: go key "${item.goKey}" is not one lower-case letter`)
    else if (item.goKey === CHORD_START_KEY) problems.push(`${item.to}: go key "${item.goKey}" is reserved`)
    owners.set(item.goKey, [...(owners.get(item.goKey) ?? []), item.to])
  }
  for (const [key, targets] of owners) {
    if (targets.length > 1) problems.push(`go key "${key}" is declared by ${targets.join(' and ')}`)
  }
  return problems
}

/** The destination of each go key among the nav items the user can see (`useNav`). */
export function goKeyTargets(visible: readonly NavItem[]): Map<string, NavItem> {
  const targets = new Map<string, NavItem>()
  for (const item of visible) {
    if (item.goKey && !targets.has(item.goKey)) targets.set(item.goKey, item)
  }
  return targets
}

/**
 * Commands the identity may run: the command's capability with its feature (write for a `/new`
 * path, so a read-only tenant sees none) and the route's own capability, the gate the page itself applies.
 */
export function visibleCommands(identity: AccessIdentity, commands: readonly AppCommand[] = appCommands()): AppCommand[] {
  return commands.filter((command) => {
    const caps = [command.capability, ...(command.anyCapabilities ?? [])]
    return caps.some(cap => canReach(identity, cap, command.to)) && canReachPath(identity, command.to)
  })
}

const goKbds = (key: string) => ['G', key.toUpperCase()]

/** Branches toggle in the sidebar; only their leaves navigate. Keep parent context for repeated “All” labels. */
function sectionItems(links: ShellNavigationLink[], parent = ''): PaletteItem[] {
  return links.flatMap((link): PaletteItem[] => {
    const label = parent ? `${parent} · ${link.label}` : link.label
    if (link.children?.length) return sectionItems(link.children, label)
    return [{ id: `section:${link.testId}`, label, icon: link.icon, to: link.to, current: !!link.active }]
  })
}

/** Follow the sidebar before typing, but keep every permitted app searchable by name. */
export function paletteNavigation(rail: ShellRailModel, pinned: readonly ShellRailItem[], visible: readonly NavItem[], label: (key: string) => string, searching: boolean): PaletteGroup[] {
  const pages = new Map(visible.map(item => [item.to, item]))
  const core = [...rail.core, ...rail.unpinned].flatMap(item => pages.get(item.to) ?? [])
  const apps = (items: readonly ShellRailItem[]) => items.map(({ id, labelKey, icon, to }) => {
    const goKey = pages.get(to)?.goKey
    return { id: `app:${id}`, app: id, label: label(labelKey), icon, to, ...(goKey ? { kbds: goKbds(goKey), kbdsHidden: true } : {}) }
  })
  const opened = new Set([...core, ...rail.base, ...rail.applications].map(item => item.to))
  const pageLabel = (item: NavItem) => label(item.labelKey)
  return [
    { id: 'goto', label: label('nav.goTo'), items: goToItems(core, pageLabel) },
    { id: 'base', label: label('nav.baseApps'), items: apps(rail.base) },
    { id: 'apps', label: label(searching ? 'nav.apps' : 'nav.myApps'), items: apps(searching ? rail.applications : pinned) },
    { id: 'pages', label: label('nav.navigation'), items: goToItems(visible.filter(item => !opened.has(item.to)), pageLabel) },
  ]
}

/** Navigation pages carry their `G` letter as a decorative hint. */
export function goToItems(visible: readonly NavItem[], label: (item: NavItem) => string): PaletteItem[] {
  return visible.map(item => ({
    id: `goto:${item.to}`,
    label: label(item),
    icon: item.icon,
    to: item.to,
    ...(item.goKey ? { kbds: goKbds(item.goKey), kbdsHidden: true } : {}),
  }))
}

/** Actions: each visible command opens its form with a return path to where the palette was opened. */
export function commandItems(commands: readonly AppCommand[], label: (key: string) => string, returnTo: string): PaletteItem[] {
  return commands.map(command => ({
    id: `command:${command.id}`,
    label: label(command.labelKey),
    icon: command.icon,
    to: { path: command.to, query: { returnTo } },
    ...(command.shortcut ? { kbds: [command.shortcut], kbdsHidden: true } : {}),
  }))
}

/** The `?` help view: the fixed table, then one `G` row per visible go key in letter order. Keys are read aloud here. */
export function helpItems(visible: readonly NavItem[], label: (key: string) => string, goTo: (item: NavItem) => string): PaletteItem[] {
  const none = { kind: 'none' } as const
  const fixed = SHORTCUT_HELP.map(entry => ({ id: `help:${entry.id}`, label: label(entry.labelKey), kbds: [...entry.kbds], action: none }))
  const go = [...goKeyTargets(visible).entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([key, item]) => ({ id: `help:go:${key}`, label: goTo(item), kbds: goKbds(key), action: none }))
  return [...fixed, ...go]
}

/**
 * Navigation in sidebar order; while a term is typed, one Search group per
 * provider (not re-filtered by Fuse: the provider already matched); then Actions. The shortcuts
 * view shows only the help. Empty groups are dropped.
 */
export function paletteGroups(input: {
  view: 'main' | 'shortcuts'
  term: string
  navigation: PaletteGroup[]
  application?: ShellNavigationItem | null
  search: readonly PaletteSearchSection[]
  actions: PaletteItem[]
  help: PaletteItem[]
  returnTo: string
  labels: { actions: string; shortcuts: string; loading: string; error: string; loadMore: string }
}): PaletteGroup[] {
  if (input.view === 'shortcuts') return [{ id: 'shortcuts', label: input.labels.shortcuts, items: input.help }]
  const search = input.term.trim() ? input.search.flatMap((section): PaletteGroup[] => {
    const items: PaletteItem[] = section.rows.slice(0, PALETTE_SECTION_LIMIT).map(row => ({
      id: `search:${section.id}:${row.id}`,
      label: row.label,
      suffix: row.caption,
      icon: section.icon,
      to: { path: row.to, query: { returnTo: input.returnTo } },
    }))
    if (section.notice) items.push({ id: `search:${section.id}:notice`, label: section.notice, icon: 'i-lucide-info', disabled: true })
    if (section.waiting && !section.rows.length) {
      items.push({ id: `search:${section.id}:loading`, label: input.labels.loading, loading: true, disabled: true })
    }
    if (section.error) {
      items.push({ id: `search:${section.id}:error`, label: input.labels.error, icon: 'i-lucide-rotate-cw', action: { kind: 'retry', section: section.id } })
    } else if (section.hasNext || section.rows.length > PALETTE_SECTION_LIMIT) {
      items.push({
        id: `search:${section.id}:more`, label: input.labels.loadMore, icon: 'i-lucide-chevrons-down',
        to: { path: '/search', query: { q: input.term, provider: section.id, returnTo: input.returnTo } },
      })
    }
    return items.length ? [{ id: `search-${section.id}`, label: section.label, items, ignoreFilter: true }] : []
  }) : []
  const app = !input.term.trim() && input.application
  return [
    ...(app ? [{ id: 'sections', label: app.label, items: app.sections.flatMap(section => sectionItems(section.items)) }] : []),
    ...input.navigation,
    ...search,
    { id: 'actions', label: input.labels.actions, items: input.actions },
  ].filter(group => group.items.length > 0)
}
