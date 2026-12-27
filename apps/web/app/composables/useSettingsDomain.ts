import type { RouteLocationRaw } from 'vue-router'
import type { IconTint } from '@liwan/ui/app/types/shell'
import type { AppIcon, SettingsDomainId } from '../modules/types'
import { settingsDomains } from './nav/settingsSections'
import { visibleSettingsDomains, type VisibleSettingsDomain } from './nav/shellModules'

/** Item contract expected by `SharedRouteTabs`. */
export interface RouteTabItem {
  key: string
  label: string
  to: RouteLocationRaw
  active: boolean
  icon?: string
  count?: number | string
  separatorBefore?: boolean
}

/** Declarative tab definition passed to `useSettingsDomain().buildTabs`. */
export interface SettingsDomainTabDef {
  id: string
  labelKey: string
  to: RouteLocationRaw
  visible: boolean
  active: boolean
  icon?: string
  count?: number | string
  separatorBefore?: boolean
}

/**
 * Resolves the signed-in user's view of one settings mental domain: its dynamic title (single-app name when only one
 * app of a paired domain is visible), description, icon, tint, reachable member pages, and filtered `SharedRouteTabs`
 * items (collapsing to an empty strip when fewer than two tabs are visible).
 */
export function useSettingsDomain(domainId: SettingsDomainId) {
  const { me } = useMe()
  const { t } = useI18n()

  const fallback = computed(() => settingsDomains().find(candidate => candidate.id === domainId) ?? null)
  const domain = computed<VisibleSettingsDomain | null>(
    () => visibleSettingsDomains(me.value).find(entry => entry.domain.id === domainId) ?? null,
  )

  const title = computed(() => {
    const key = domain.value?.labelKey ?? fallback.value?.labelKey
    return key ? t(key) : ''
  })
  const description = computed(() => {
    const key = domain.value?.domain.descriptionKey ?? fallback.value?.descriptionKey
    return key ? t(key) : ''
  })
  const icon = computed<AppIcon>(() => domain.value?.domain.icon ?? fallback.value?.icon ?? 'i-lucide-settings')
  const tint = computed<IconTint>(() => domain.value?.domain.tint ?? fallback.value?.tint ?? 'ink')
  const visiblePageIds = computed<string[]>(() => domain.value?.entries.map(entry => entry.page.id) ?? [])

  function hasPage(pageId: string): boolean {
    return visiblePageIds.value.includes(pageId)
  }

  function pageTarget(pageId: string): string | null {
    const entry = domain.value?.entries.find(candidate => candidate.page.id === pageId)
    return entry ? (entry.parts[0]?.to ?? entry.page.to) : null
  }

  function buildTabs(defs: readonly SettingsDomainTabDef[]): RouteTabItem[] {
    const visible = defs.filter(def => def.visible)
    if (visible.length < 2) return []
    return visible.map(def => ({
      key: `settings-domain-tab-${def.id}`,
      label: t(def.labelKey),
      to: def.to,
      active: def.active,
      ...(def.icon ? { icon: def.icon } : {}),
      ...(def.count !== undefined ? { count: def.count } : {}),
      ...(def.separatorBefore ? { separatorBefore: def.separatorBefore } : {}),
    }))
  }

  return {
    domain,
    title,
    description,
    icon,
    tint,
    visiblePageIds,
    hasPage,
    pageTarget,
    buildTabs,
  }
}
