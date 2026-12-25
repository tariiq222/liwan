// Relative imports: unit-tested directly under plain vitest.
import { activeShellModule, contextModuleFor } from './activeRoute'
import { allNavItems, contextLinksForModule, LAUNCHER_MODULE, moduleContextLinks, shellModuleList, type ShellContextLink } from './shellModules'
import { canReachPath, isNavPathActive, type AccessIdentity } from '../../utils/accessPolicy'

import type { ShellCrumb } from '@liwan/ui/app/types/shell'

const normalize = (path: string) => path.replace(/\/+$/, '') || '/'
const target = (to: unknown): string => (typeof to === 'string' ? to : (to as { path?: string } | null)?.path ?? '')

function matchedPrefixLength(path: string, link: ShellContextLink): number {
  if (link.excludeWithin?.some(prefix => isNavPathActive(path, prefix))) return -1
  if (link.withinPaths?.length) {
    let best = -1
    for (const prefix of link.withinPaths) {
      if (isNavPathActive(path, prefix) && prefix.length > best) best = prefix.length
    }
    return best
  }
  const linkTarget = target(link.to)
  return linkTarget && isNavPathActive(path, linkTarget) ? linkTarget.length : -1
}

function bestMatchingSection(path: string, links: readonly ShellContextLink[]): ShellContextLink | undefined {
  let best: ShellContextLink | undefined
  let bestLength = -1
  for (const link of links) {
    if (link.pinned) continue
    const length = matchedPrefixLength(path, link)
    if (length > bestLength) {
      best = link
      bestLength = length
    }
  }
  return best
}

/**
 * The header trail (Tasmim spec §5): rail module › active context section › page title.
 * Repeated labels and repeated targets collapse; the last crumb is the current page and
 * carries no link. A module links to its visible rail target; one the user cannot see keeps its
 * label without a link.
 */
export function shellBreadcrumb(input: { path: string; pageTitle?: string | null; t: (key: string) => string; rail: readonly { id: string; to: string }[]; identity?: AccessIdentity }): ShellCrumb[] {
  if (normalize(input.path).startsWith('/account/')) return [{ label: input.t('nav.account'), to: '/account' }]
  const crumbs: ShellCrumb[] = []
  const push = (crumb: ShellCrumb) => {
    const entry: ShellCrumb = crumb.to ? { label: crumb.label, to: crumb.to } : { label: crumb.label }
    const last = crumbs.at(-1)
    if (last && (last.label === entry.label || (entry.to && last.to === entry.to))) return
    crumbs.push(entry)
  }
  // True when the path is exactly the active section's own page.
  let sectionIsPage = false
  const module = activeShellModule(input.path)
  const definition = module ? [LAUNCHER_MODULE, ...shellModuleList()].find(item => item.id === module) : undefined
  if (definition) push({ label: input.t(definition.labelKey), to: definition === LAUNCHER_MODULE ? LAUNCHER_MODULE.to : input.rail.find(item => item.id === definition.id)?.to })
  const contextModule = contextModuleFor(module)
  if (contextModule) {
    // For Settings with an identity, resolve from visible domains first so paired single-app titles and reachable
    // landing targets match the sidebar; fall back to the full domain set when the ancestor itself is unreachable.
    const section = (contextModule === 'settings' && input.identity
      ? bestMatchingSection(input.path, contextLinksForModule(contextModule, input.identity, input.path))
      : undefined) ?? bestMatchingSection(input.path, moduleContextLinks(contextModule, input.path))
    if (section) {
      const before = crumbs.length
      const sectionPath = target(section.to)
      // Sidebar labels may be abbreviated; the trail keeps the owning navigation label (Settings domains already carry it).
      const labelKey = contextModule === 'settings'
        ? section.labelKey
        : allNavItems().find(item => normalize(item.to) === normalize(sectionPath))?.labelKey ?? section.labelKey
      const reachable = !input.identity || !sectionPath || canReachPath(input.identity, sectionPath)
      push({ label: input.t(labelKey), to: reachable && sectionPath ? sectionPath : undefined })
      sectionIsPage = crumbs.length > before && normalize(target(section.to)) === normalize(input.path)
    }
  }
  const title = input.pageTitle?.trim()
  // The page registers its heading after the server rendered this header, so the title is unknown on
  // the first paint. Drop a section's own crumb now instead of only after hydration.
  if (!title && sectionIsPage) return crumbs.slice(0, -1)
  // The page heading already names the current page. On a list page the last crumb is that same
  // label, so it is dropped and the trail ends at its parent (which keeps its link); a record page
  // keeps its title as the last crumb. A page with no parent shows no trail.
  if (title) {
    if (crumbs.at(-1)?.label === title) return crumbs.slice(0, -1)
    if (!crumbs.length) return []
    crumbs.push({ label: title })
  }
  if (crumbs.length) crumbs[crumbs.length - 1] = { label: crumbs.at(-1)!.label }
  return crumbs
}
