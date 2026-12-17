import { describe, expect, it } from 'vitest'
import type { AccessAuditSummary, AdminUserSummary, RoleSummary } from '@liwan/contracts'
import { eventPreview, rolePreview, userPreview } from '../settingsPreview'

const labels = { t: (key: string) => (key === 'app.listSeparator' ? '، ' : key), te: () => false, locale: 'ar' }
const name = (ar: string) => ({ ar, en: null })

describe('settings preview rows', () => {
  it('a user keeps real account status separate from the protected tag', () => {
    const user = { id: 4, name: 'سارة', login: 'sara', active: true, protected: false, read_only: false, invitation: null, assignments: [{ id: 1, role: { name: name('مدير') } }, { id: 2, role: { name: name('مراجع') } }] } as unknown as AdminUserSummary
    const row = userPreview(user, labels)
    expect(row).toMatchObject({ id: 4, to: '/settings/team/users/4', name: 'سارة', person: { id: 4, name: 'سارة' }, secondary: 'sara · مدير، مراجع', badge: { label: 'access.active', tone: 'success' } })
    expect(row.protectedLabel).toBeUndefined()
    expect(userPreview({ ...user, assignments: [] } as AdminUserSummary, labels).secondary).toBe('sara · access.users.noRoles')

    const protectedActive = userPreview({ ...user, protected: true } as AdminUserSummary, labels)
    expect(protectedActive.protectedLabel).toBe('access.protected')
    expect(protectedActive.badge).toEqual({ label: 'access.active', tone: 'success' })

    const protectedStopped = userPreview({ ...user, active: false, protected: true } as AdminUserSummary, labels)
    expect(protectedStopped.protectedLabel).toBe('access.protected')
    expect(protectedStopped.badge).toEqual({ label: 'access.disabled', tone: 'warning' })
  })

  it('a role shows its description, user count, inline protection tag, and a badge only when disabled', () => {
    const role = { id: 3, key: 'custom', type: 'custom', name: name('مراجع'), description: 'يقرأ فقط', active: true, protected: false, user_count: 5 } as unknown as RoleSummary
    const customRow = rolePreview(role, labels)
    expect(customRow).toMatchObject({ to: '/settings/team/roles/3', name: 'مراجع', icon: 'i-lucide-shield-check', secondary: 'يقرأ فقط · access.roles.columns.users: 5' })
    expect(customRow.protectedLabel).toBeUndefined()
    expect(customRow.badge).toBeUndefined()

    const protectedActive = rolePreview({ ...role, protected: true } as RoleSummary, labels)
    expect(protectedActive.protectedLabel).toBe('access.protected')
    expect(protectedActive.badge).toBeUndefined()

    const disabledRole = rolePreview({ ...role, active: false, protected: true } as RoleSummary, labels)
    expect(disabledRole.protectedLabel).toBe('access.protected')
    expect(disabledRole.badge).toEqual({ label: 'access.disabled', tone: 'warning' })
  })

  it('strips trailing sentence periods from role descriptions so `. ·` double punctuation never renders', () => {
    const customWithDot = { id: 10, key: 'custom', type: 'custom', name: name('محاسب'), description: 'يدير القيود المحاسبية. ', active: true, protected: false, user_count: 3 } as unknown as RoleSummary
    expect(rolePreview(customWithDot, labels).secondary).toBe('يدير القيود المحاسبية · access.roles.columns.users: 3')
    expect(rolePreview(customWithDot, labels).secondary).not.toContain('. ·')

    const builtinLabels = {
      t: (key: string) => (key === 'access.roles.descriptions.system_admin' ? 'يدير النظام بالكامل.' : key),
      te: (key: string) => key === 'access.roles.descriptions.system_admin',
      locale: 'ar',
    }
    const builtinRole = { id: 11, key: 'system_admin', type: 'built_in', name: name('مدير النظام'), description: 'Full access.', active: true, protected: true, user_count: 2 } as unknown as RoleSummary
    expect(rolePreview(builtinRole, builtinLabels).secondary).toBe('يدير النظام بالكامل · access.roles.columns.users: 2')

    const fullwidthDot = { ...customWithDot, description: 'يدير النظام。' } as unknown as RoleSummary
    expect(rolePreview(fullwidthDot, labels).secondary).toBe('يدير النظام · access.roles.columns.users: 3')

    const dotOnly = { ...customWithDot, description: '...' } as unknown as RoleSummary
    expect(rolePreview(dotOnly, labels).secondary).toBe('access.roles.columns.users: 3')
  })

  it('an access-log event is its action over target, actor and time', () => {
    const event = { id: 9, action: 'role.created', actor: null, target: { name: 'مراجع' }, occurred_at: '2030-01-15T10:30:00Z' } as unknown as AccessAuditSummary
    const row = eventPreview(event, 'أُنشئ دور', labels)
    expect(row).toMatchObject({ to: '/settings/team/access-log/9', name: 'أُنشئ دور', badge: { tone: 'success' } })
    expect(row.secondary?.startsWith('مراجع · access.audit.system · ')).toBe(true)
  })
})
