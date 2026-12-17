import type { AccessAuditSummary, AdminUserSummary, RoleSummary } from '@liwan/contracts'
import { accessBadge } from '../components/access/accessBadge'
import { builtinRoleDescription } from './labelFallback'
import { formatLiwanDateTime } from '@liwan/ui/app/composables/calendarDate'
import type { RouteLocationRaw } from 'vue-router'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import { joinList } from './listFormat'

/** One row of a settings preview card: a chip (a person or an icon), a name, an optional protection tag, one muted line and at most one pill. */
export interface SettingsPreviewItem {
  id: number | string
  to: RouteLocationRaw
  name: string
  protectedLabel?: string
  secondary?: string
  person?: { id: number; name: string }
  icon?: string
  badge?: { label: string; tone: StatusTone }
}

// The rows of the team preview cards on /settings/team: one name, one muted line and at most one pill each.
interface Labels {
  t: (key: string, ...args: never[]) => string
  te: (key: string) => boolean
  locale: string
}
const roleName = (role: { name: { ar: string; en: string | null } }, locale: string) => role.name[locale === 'ar' ? 'ar' : 'en'] ?? role.name.ar
const SEPARATOR = ' · '

export function userPreview(user: AdminUserSummary, { t, locale }: Labels): SettingsPreviewItem {
  const badge = accessBadge({ active: user.active, readOnly: user.read_only, invitation: user.invitation })
  const roles = joinList(user.assignments.map(assignment => roleName(assignment.role, locale)), t) || t('access.users.noRoles')
  return {
    id: user.id,
    to: `/settings/team/users/${user.id}`,
    name: user.name,
    ...(user.protected ? { protectedLabel: t('access.protected') } : {}),
    person: { id: user.id, name: user.name },
    secondary: [user.login, roles].join(SEPARATOR),
    badge: { label: t(badge.labelKey), tone: badge.tone },
  }
}

export function rolePreview(role: RoleSummary, { t, te, locale }: Labels): SettingsPreviewItem {
  const count = `${t('access.roles.columns.users')}: ${role.user_count}`
  const rawDescription = builtinRoleDescription(role, t as never, te as never)
  const description = rawDescription ? rawDescription.trim().replace(/[.。]+$/, '') : ''
  return {
    id: role.id,
    to: `/settings/team/roles/${role.id}`,
    name: roleName(role, locale),
    ...(role.protected ? { protectedLabel: t('access.protected') } : {}),
    icon: 'i-lucide-shield-check',
    secondary: [description, count].filter(Boolean).join(SEPARATOR),
    ...(!role.active ? { badge: { label: t('access.disabled'), tone: 'warning' as const } } : {}),
  }
}

export function eventPreview(event: AccessAuditSummary, actionLabel: string, { t, locale }: Labels): SettingsPreviewItem {
  const actor = event.actor?.name ?? t('access.audit.system')
  return { id: event.id, to: `/settings/team/access-log/${event.id}`, name: actionLabel, icon: 'i-lucide-history', secondary: [event.target.name, actor, formatLiwanDateTime(event.occurred_at)].join(SEPARATOR), badge: { label: t('access.audit.succeeded'), tone: 'success' } }
}
