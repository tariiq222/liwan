// Relative imports: unit-tested directly under plain vitest.
import { activeShellModule, contextModuleFor } from '../composables/nav/activeRoute'
import { allNavItems, LAUNCHER_MODULE, moduleContextLinks, shellModuleList, type ShellContextLink } from '../composables/nav/shellModules'
import { isNavPathActive } from './accessPolicy'

const normalize = (path: string) => path.replace(/\/+$/, '') || '/'
const target = (to: unknown): string => (typeof to === 'string' ? to : (to as { path?: string } | null)?.path ?? '')

const STATIC_ROUTE_LABELS: Readonly<Record<string, string>> = {
  '/': 'nav.home',
  '/search': 'app.search',
  '/notifications': 'notifications.title',
  '/apps': 'nav.allApps',
  '/account': 'nav.account',
  '/help': 'help.title',
}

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

function resolveRouteLabel(input: {
  path: string
  activeModule?: string | null
  rail?: readonly { id: string; labelKey?: string; to: string }[]
  t: (key: string) => string
}): string | null {
  const path = normalize(input.path)
  if (STATIC_ROUTE_LABELS[path]) return input.t(STATIC_ROUTE_LABELS[path])
  if (path.startsWith('/account/')) return input.t('nav.account')

  const navMatch = allNavItems().find(item => normalize(item.to) === path)
  if (navMatch) return input.t(navMatch.labelKey)

  const module = input.activeModule ?? activeShellModule(path)
  const contextModule = contextModuleFor(module)
  if (contextModule) {
    const section = bestMatchingSection(path, moduleContextLinks(contextModule, path))
    if (section) {
      const sectionPath = target(section.to)
      const labelKey = contextModule === 'settings'
        ? section.labelKey
        : allNavItems().find(item => normalize(item.to) === normalize(sectionPath))?.labelKey ?? section.labelKey
      return input.t(labelKey)
    }
  }

  if (module) {
    const railMatch = input.rail?.find(item => item.id === module && item.labelKey)
    if (railMatch?.labelKey) return input.t(railMatch.labelKey)
    const definition = [LAUNCHER_MODULE, ...shellModuleList()].find(item => item.id === module)
    if (definition) return input.t(definition.labelKey)
  }

  return null
}

/**
 * Formats the browser `<title>` for any page inside the shell layout:
 * `<page title> · <brand or product name>`, avoiding duplicate `"A · A"`.
 */
export function shellDocumentTitle(input: {
  path: string
  pageTitle?: string | null
  activeModule?: string | null
  rail?: readonly { id: string; labelKey?: string; to: string }[]
  brandingName?: string | null
  t: (key: string) => string
}): string {
  const product = input.brandingName?.trim() || input.t('app.productName')
  const page = input.pageTitle?.trim() || resolveRouteLabel(input)?.trim() || ''
  if (!page || page.toLocaleLowerCase() === product.toLocaleLowerCase()) return product
  return `${page} · ${product}`
}
