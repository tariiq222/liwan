import { useMediaQuery } from '@vueuse/core'
import { computed, inject, type ComputedRef, type InjectionKey } from 'vue'

export const SIDEBAR_DRAWER = Symbol('sidebar-drawer')
export const SIDEBAR_DOCK_COLLAPSED: InjectionKey<ComputedRef<boolean>> = Symbol('sidebar-dock-collapsed')

/** The widths where the sidebar is the icon-only strip (shell.css: 84px between 768px and 1099px). */
export const SIDEBAR_COLLAPSED_QUERY = '(min-width: 768px) and (max-width: 1099px)'
export const SIDEBAR_DESKTOP_QUERY = '(min-width: 1100px)'

/**
 * True while the sidebar shows icons only (either on tablet widths 768px–1099px, or on desktop >= 1100px while the
 * docked AI panel auto-slims the sidebar). False on the server and until this component has hydrated: the media query
 * answers during client setup, and a value that differs from the server render makes hydration keep the inline
 * branch next to the popover that replaces it.
 */
export function useSidebarCollapsed() {
  if (inject(SIDEBAR_DRAWER, false)) return computed(() => false)
  const matches = useMediaQuery(SIDEBAR_COLLAPSED_QUERY)
  const desktop = useMediaQuery(SIDEBAR_DESKTOP_QUERY)
  const dockCollapsed = inject(SIDEBAR_DOCK_COLLAPSED, computed(() => false))
  const hydrated = useHydrated()
  return computed(() => hydrated.value && (matches.value || (desktop.value && dockCollapsed.value)))
}
