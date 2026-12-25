import type { RouteLocationRaw } from 'vue-router'

/** One crumb of the header trail; the last one is the current page and carries no link. */
export interface ShellCrumb { label: string; to?: string }

/** One rail entry (an application, home or settings) as the shell models list it; vendor-admin lists its own pages the same way. */
export interface ShellRailItem { id: string; labelKey: string; shortLabelKey?: string; icon: string; to: string }

/** Fixed destinations, the scrollable applications and the utility slot. */
export interface ShellRailGroups { top: ShellRailItem[]; applications: ShellRailItem[]; utility: ShellRailItem[] }

/** Soft icon tile tint keys (`tokens.css` `--liwan-tint-<tint>-{bg,fg}`). */
export type IconTint = 'ink' | 'indigo' | 'emerald' | 'coral' | 'blue' | 'teal' | 'violet' | 'amber' | 'sky'

/**
 * One sidebar link. `app` is an application id: the row then
 * shows that application's coloured icon tile instead of a bare icon. `tint` paints a soft icon tile when `app` is absent.
 * `count` draws a badge only when positive (capped at `99+`); zero or absent draws nothing.
 */
export interface ShellQuickItem { id: string; label: string; icon: string; to: RouteLocationRaw; active?: boolean; count?: number; app?: string; tint?: IconTint }

/**
 * One button of the sidebar's bottom row: a link when `to` is set, a plain button otherwise. `label` is its caption, short
 * enough for one line in a third of the column; `tip`, when it says more than the caption (the full name, or «قريبًا»), is
 * its accessible name and its tooltip, which a `disabled` button shows at every width.
 */
export interface ShellFooterTool { id: string; label: string; tip?: string; icon: string; to?: RouteLocationRaw; active?: boolean; /** A button that is announced as disabled yet stays focusable, so its tooltip shows. */ disabled?: boolean }

/** A link row of the sidebar, optionally with nested rows; `testId` is the full Playwright hook of the row. */
export interface ShellNavigationLink extends ShellQuickItem {
  testId: string
  children?: ShellNavigationLink[]
}

export interface ShellSubListSection {
  id: string
  title: string
  items: ShellNavigationLink[]
}

/** One application's destinations: the body of the sidebar while that application is open. */
export interface ShellNavigationItem {
  id: string
  label: string
  icon: string
  to: RouteLocationRaw
  active: boolean
  sections: ShellSubListSection[]
}

/** One destination of the bottom tab bar; an item without `to` is a button («المزيد» opens the drawer). */
export interface ShellTabItem { id: string; label: string; icon: string; to?: string; active: boolean; testId?: string; /** The unread or open count the sidebar's core row shows for the same application. */ count?: number }
