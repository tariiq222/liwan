// Relative imports: this module is unit-tested directly under plain vitest.
import type { ShellRailItem } from '@liwan/ui/app/types/shell'
import type { ShellRailModel } from './sidebarModel'

export const RAIL_PINS_COOKIE = 'liwan-rail-pins'

/** Pins are presentation ids of one person in one company; permissions always supply the available set. */
export interface RailPinsCookie { owner: string; ids: string[] }

export function railPinsOwner(companyId?: number, userId?: number): string | null {
  return companyId && userId ? `${companyId}:${userId}` : null
}

export function savedRailPins(cookie: RailPinsCookie | null | undefined, owner: string | null): string[] | null {
  return owner && cookie?.owner === owner && Array.isArray(cookie.ids) ? cookie.ids : null
}

/** Unsaved demos start empty; ordinary workspaces start full. A saved empty list stays empty. */
export function resolveRailPins(available: readonly string[], saved: readonly string[] | null, isDemo = false): string[] {
  if (saved === null) return isDemo ? [] : [...available]
  const permitted = new Set(available)
  return [...new Set(saved)].filter(id => permitted.has(id))
}

export function toggleRailPin(pins: readonly string[], id: string): string[] {
  if (pins.includes(id)) return pins.filter(pin => pin !== id)
  return [...pins, id]
}

/**
 * The «تطبيقاتي» list of the sidebar: the applications the user pinned, in manifest order. The free base-system
 * applications are the core icon row and the base section, and settings is in the sidebar footer, so none is listed here.
 */
export function pinnedApplications(rail: ShellRailModel, pins: readonly string[]): ShellRailItem[] {
  return rail.applications.filter(item => pins.includes(item.id))
}
