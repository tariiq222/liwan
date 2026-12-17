import type { RouteLocationRaw } from 'vue-router'
// Relative imports: the `@/` alias does not resolve for value imports under a
// plain `vitest run`, and this module is unit-tested directly.
import { normalizedPath } from '../../utils/routePath'
import type { AppIcon } from '../../modules/types'

/** A preset of the page's list: a link whose query the page already understands. */
export interface QuickViewLink { id: string; labelKey: string; icon: AppIcon; to: RouteLocationRaw; active: boolean }
export interface QuickViewsModel { views: QuickViewLink[] }

export interface QuickViewsInput {
  path: string
  query: Record<string, unknown>
  can: (capability: string) => boolean
}

type Preset = Record<string, string>
interface ViewSpec { id: string; labelKey: string; icon: AppIcon; preset: Preset }
interface ListSpec {
  path: string
  /** Query keys the presets own: a view is active when every one of them equals the preset's value (or is absent). */
  presetKeys: readonly string[]
  views: ViewSpec[]
}

const EMPTY: QuickViewsModel = { views: [] }

function firstValue(value: unknown): string | undefined {
  const first = Array.isArray(value) ? value[0] : value
  return typeof first === 'string' ? first : undefined
}

/** True when the URL holds exactly this preset for every key the presets own; a page that ignores a key still compares by URL. */
function presetActive(query: Record<string, unknown>, keys: readonly string[], preset: Preset): boolean {
  return keys.every(key => firstValue(query[key]) === preset[key])
}

function listModel(spec: ListSpec, query: Record<string, unknown>): QuickViewsModel {
  const views = spec.views.map(view => ({
    id: view.id,
    labelKey: view.labelKey,
    icon: view.icon,
    to: { path: spec.path, query: view.preset },
    active: presetActive(query, spec.presetKeys, view.preset),
  }))
  return { views }
}

const MEETING_LIST: ListSpec = {
  path: '/meetings',
  presetKeys: ['mine', 'state'],
  views: [
    { id: 'mine', labelKey: 'meetingsUi.mine', icon: 'i-lucide-user-round', preset: { mine: '1' } },
    { id: 'draft', labelKey: 'meetingsUi.state.draft', icon: 'i-lucide-file-pen', preset: { state: 'draft' } },
    { id: 'confirmed', labelKey: 'meetingsUi.state.confirmed', icon: 'i-lucide-calendar-check', preset: { state: 'confirmed' } },
    { id: 'done', labelKey: 'meetingsUi.state.done', icon: 'i-lucide-circle-check', preset: { state: 'done' } },
  ],
}

const USER_LIST: ListSpec = {
  path: '/settings/team/users',
  presetKeys: ['status'],
  views: [
    { id: 'active', labelKey: 'access.active', icon: 'i-lucide-user-check', preset: { status: 'active' } },
    { id: 'stopped', labelKey: 'access.disabled', icon: 'i-lucide-user-x', preset: { status: 'stopped' } },
  ],
}

/**
 * The quick views of a page: presets of the current list, each a route the page already understands, by path. The sidebar
 * lists navigation only, so there are no create actions here. A page without views gets an empty model.
 */
export function quickViewsModel(input: QuickViewsInput): QuickViewsModel {
  const path = normalizedPath(input.path)

  if (path === '/meetings') return listModel(MEETING_LIST, input.query)
  if (path === '/documents') {
    return { views: input.can('documents.items.archive') ? [{ id: 'archived-documents', labelKey: 'documents.archived', icon: 'i-lucide-archive' as AppIcon, to: { path: '/documents', query: { archived: '1' } }, active: firstValue(input.query.archived) === '1' }] : [] }
  }
  if (path === '/settings/team/users') return listModel(USER_LIST, input.query)
  return EMPTY
}
