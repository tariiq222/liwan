import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { setupSfc, mutation } from '../../components/access/__tests__/sfcSetup'

// Both queries have already resolved when navigation from the role detail mounts the create panel.
describe('role clone', () => {
  it('prefills from warm role and catalog caches without waiting for a query change', () => {
    const { state } = setupSfc(resolve(import.meta.dirname, '../settings/team/roles/new.vue'), {}, {
      useRoute: () => ({ query: { clone: '7' }, hash: '' }),
      useRouter: () => ({ resolve: () => ({ fullPath: '/settings/team/roles' }) }),
      useAccess: () => ({ can: () => true }), useRecordListPaths: () => Vue.ref([]),
      useCreateAdminRole: () => mutation(vi.fn()), adminListQuery: () => ({}), owningListBack: () => '/settings/team/roles',
      builtinRoleDescription: () => 'Source description',
      useAdminRole: () => ({ data: Vue.ref({ name: { ar: 'فريق', en: 'Team' }, description: 'Source description', permissions: ['access.users.read', 'access.roles.manage'] }) }),
      useAdminPermissionCatalog: () => ({ data: Vue.ref({ items: [{ key: 'access.users.read', custom_role_allowed: true, domain: 'access' }, { key: 'access.roles.manage', custom_role_allowed: false, domain: 'access' }] }) }),
    })
    expect(state.nameAr.value).toBe('فريق - نسخة')
    expect(state.nameEn.value).toBe('Team - copy')
    expect(state.description.value).toBe('Source description')
    expect(state.selected.value).toEqual(['access.users.read'])
  })
})
