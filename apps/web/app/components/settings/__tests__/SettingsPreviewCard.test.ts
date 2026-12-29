import { resolve } from 'node:path'
import * as Vue from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { AUDIT_ACTION_LABELS } from '../../access/audit/auditActionLabels'
import { eventPreview, rolePreview, userPreview } from '../../../utils/settingsPreview'

const previewCardFile = resolve(import.meta.dirname, '../SettingsPreviewCard.vue')
const previewRowFile = resolve(import.meta.dirname, '../SettingsPreviewRow.vue')
const teamPageFile = resolve(import.meta.dirname, '../../../pages/settings/team/index.vue')

const recordSection = Vue.defineComponent({
  inheritAttrs: false,
  props: ['title', 'description', 'id'],
  setup(props, { attrs, slots }) {
    return () => Vue.h('section', { ...attrs, id: props.id, 'data-title': props.title, 'data-description': props.description }, [
      slots.actions ? Vue.h('div', { 'data-slot': 'actions' }, slots.actions()) : null,
      slots.default?.(),
    ])
  },
})
const passthrough = Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs, slots }) { return () => Vue.h('div', attrs, slots.default?.()) } })
const cardStubs = { ...DEFAULT_STUBS, SharedRecordSection: recordSection, UInput: passthrough }

beforeEach(() => {
  vi.stubGlobal('useI18n', () => ({
    t: (key: string, params?: Record<string, unknown>) => (params ? `${key}:${JSON.stringify(params)}` : key),
    te: () => true,
    locale: Vue.ref('ar'),
  }))
})

describe('SettingsPreviewCard', () => {
  it('defaults to settings.preview.latest, accepts a custom description and forwards #actions', async () => {
    const defaultHtml = await renderShared(
      previewCardFile,
      { title: 'Users', allLabel: 'All users', allTo: '/settings/team/users', testId: 'users-card' },
      {},
      { stubs: cardStubs },
    )
    expect(defaultHtml).toContain('data-description="settings.preview.latest"')
    expect(defaultHtml).not.toContain('data-slot="actions"')

    const card = loadShared(previewCardFile, {})
    const app = Vue.createSSRApp({
      render: () => Vue.h(
        card,
        { title: 'Users', description: 'Latest 5 of 12', allLabel: 'All users', allTo: '/settings/team/users', testId: 'users-card' },
        {
          actions: () => Vue.h('a', { href: '/settings/team/users/new' }, 'Create'),
          default: () => Vue.h('p', 'rows'),
        },
      ),
    })
    for (const [name, stub] of Object.entries(cardStubs)) app.component(name, stub)
    const { renderToString } = await import('@vue/server-renderer')
    const customHtml = await renderToString(app)
    expect(customHtml).toContain('data-description="Latest 5 of 12"')
    expect(customHtml).toContain('data-slot="actions"')
    expect(customHtml).toContain('/settings/team/users/new')
    expect(customHtml).toContain('justify-start')
    expect(customHtml).not.toContain('justify-end')

    const searchHtml = await renderShared(
      previewCardFile,
      { title: 'Users', allLabel: 'All users', allTo: '/settings/team/users', searchPlaceholder: 'Search by name or username across 12 users…', searchTestId: 'card-search' },
      {},
      { stubs: cardStubs },
    )
    expect(searchHtml).not.toContain('data-slot="actions"')
    expect(searchHtml).toMatch(/class="border-b border-default px-\(--liwan-card-pad\) py-2\.5"[\s\S]*size="md"[\s\S]*class="w-full max-w-sm"[\s\S]*placeholder="Search by name or username across 12 users…"[\s\S]*data-testid="card-search"/)
  })

  it('renders SettingsPreviewRow with a trailing directional chevron, text-sm toned secondary metadata, and inline protection lock tag', async () => {
    const html = await renderShared(
      previewRowFile,
      { item: { id: 1, name: 'Tariq', protectedLabel: 'Protected', secondary: 'tariq@liwan.sa', to: '/settings/team/users/1', icon: 'i-lucide-user' } },
      {},
      { stubs: { ...DEFAULT_STUBS, SharedPersonAvatar: passthrough, SharedStatusBadge: passthrough } },
    )
    expect(html).toContain('text-sm text-toned')
    expect(html).toContain('data-testid="settings-preview-protected"')
    expect(html).toContain('i-lucide-lock')
    expect(html).toContain('Protected')
    expect(html).toContain('i-lucide-chevron-left')
    expect(html).toContain('ltr:rotate-180')
  })
})

describe('team settings overview page', () => {
  async function renderTeam({
    capabilities = ['access.users.read', 'access.users.grant', 'access.roles.read', 'access.roles.manage', 'access.audit.read'],
    usersData = { items: [{ id: 1, name: 'Tariq', login: 't@x.sa', active: true, protected: false, assignments: [] }], total: 12 },
    rolesData = { items: [{ id: 2, name: { ar: 'مدير', en: 'Admin' }, code: 'system_admin', description: null, built_in: true, active: true, protected: true, user_count: 3 }], total: 8 },
    eventsData = { items: [], total: 0 },
  } = {}) {
    const messages = {
      'settings.preview.latest': 'Latest records',
      'settings.preview.latestOf': 'Latest {shown} of {total}',
      'settings.preview.showingOf': 'Showing {shown} of {total}',
      'settings.preview.searchUsersCount': 'Search by name or username across {count} users…',
      'settings.preview.searchRolesCount': 'Search by role name across {count} roles…',
    }
    const PreviewCard = loadShared(previewCardFile, { messages })
    const query = (data: unknown) => ({ data: Vue.ref(data), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() })
    const userParams: Array<Vue.MaybeRefOrGetter<Record<string, unknown>>> = []
    const roleParams: Array<Vue.MaybeRefOrGetter<Record<string, unknown>>> = []
    const html = await renderShared(
      teamPageFile,
      {},
      {},
      {
        messages,
        stubs: {
          ...cardStubs,
          SharedSettingsPage: passthrough,
          SharedPageHeader: passthrough,
          SharedForbiddenState: passthrough,
          SharedPageState: passthrough,
          SharedRouteTabs: Vue.defineComponent({
            inheritAttrs: false,
            props: ['items'],
            setup: props => () => Vue.h('nav', { 'data-testid': 'route-tabs', 'data-count': String(props.items?.length ?? 0) }),
          }),
          SharedSettingsNavList: Vue.defineComponent({
            inheritAttrs: false,
            props: ['title', 'description', 'id', 'testId'],
            setup: (props, { attrs, slots }) => () => Vue.h('section', { ...attrs, id: props.id, 'data-testid': props.testId, 'data-title': props.title, 'data-slot': 'settings-nav-list' }, slots.default?.()),
          }),
          SharedSettingsNavRow: Vue.defineComponent({
            inheritAttrs: false,
            props: ['label', 'summary', 'icon', 'tint', 'to', 'testId'],
            setup: props => () => Vue.h('a', { 'data-slot': 'settings-nav-row', 'data-testid': props.testId, 'data-tint': props.tint, to: props.to }, props.label),
          }),
          SharedSettingsSection: passthrough,
        },
        globals: {
          useAccess: () => ({
            can: (cap: string) => capabilities.includes(cap),
            canView: (cap: string) => capabilities.includes(cap),
          }),
          useSettingsDomain: () => ({
            title: Vue.computed(() => 'settings.domains.team.title'),
            description: Vue.computed(() => 'settings.domains.team.description'),
            icon: Vue.computed(() => 'i-lucide-users'),
          }),
          useSettingsPage: () => ({
            parts: Vue.ref(['users', 'roles', 'branches', 'access-policy', 'support-access', 'access-log'].map(id => ({ id }))),
            shows: () => true,
            tabItems: Vue.ref([
              { key: 'settings-tab-people', label: 'settings.domains.team.tabs.people', to: { query: { tab: 'people' }, hash: '' }, active: true },
              { key: 'settings-tab-branches', label: 'settings.domains.team.tabs.branches', to: { query: { tab: 'branches' }, hash: '' }, active: false },
              { key: 'settings-tab-settings', label: 'settings.domains.team.tabs.settings', to: { query: { tab: 'settings' }, hash: '' }, active: false },
            ]),
            inTab: () => true,
          }),
        },
        modules: {
          '@/components/access/branches/BranchStrictCard.vue': { __esModule: true, default: Vue.defineComponent({
            props: ['scope', 'path', 'canRead', 'canEdit'],
            setup: props => () => Vue.h('div', { 'data-switch': `${props.scope} ${props.path} read=${props.canRead} edit=${props.canEdit}` }),
          }) },
          '@/components/settings/SettingsPreviewCard.vue': { __esModule: true, default: PreviewCard },
          '@/components/settings/SettingsPreviewList.vue': { __esModule: true, default: passthrough },
          '@/components/access/SelfGrantPolicyCard.vue': { __esModule: true, default: passthrough },
          '@/composables/useAdminUsers': { useAdminUsers: (params: Vue.MaybeRefOrGetter<Record<string, unknown>>) => { userParams.push(params); return query(usersData) } },
          '@/composables/useAdminRoles': { useAdminRoles: (params: Vue.MaybeRefOrGetter<Record<string, unknown>>) => { roleParams.push(params); return query(rolesData) } },
          '@/composables/useAdminAudit': { useAdminAuditLog: () => query(eventsData) },
          '@/composables/useBranchAccess': { useBranchPolicy: () => query(undefined) },
          '@/composables/useAccessPolicy': { useAccessPolicy: () => query({ mode: 'restricted', revision: 1 }) },
          '@/components/access/support/SupportAccessCard.vue': { __esModule: true, default: passthrough },
          '@/composables/useSupportAccess': { useSupportAccess: () => query({ support_access_enabled: true, approval_settings: false, version: 'p1' }) },
          '@/components/access/audit/auditActionLabels': { AUDIT_ACTION_LABELS },
          '@/utils/settingsPreview': { userPreview, rolePreview, eventPreview },
        },
      },
    )
    expect(Vue.toValue(userParams[0])).toEqual({ limit: 5, q: undefined })
    expect(Vue.toValue(roleParams[0])).toEqual({ limit: 5, q: undefined })
    return html
  }

  it('orders sections to match the sidebar, shows exact counts and exposes capability-gated create actions', async () => {
    const html = await renderTeam()
    const order = ['id="users"', 'id="roles"', 'id="branches"', 'id="access-policy"', 'id="support-access"', 'id="access-log"'].map(id => html.indexOf(id))
    expect(order.every(index => index >= 0)).toBe(true)
    expect(order).toEqual([...order].sort((a, b) => a - b))
    expect(html).toContain('data-description="Latest 1 of 12"')
    expect(html).toContain('data-description="Showing 1 of 8"')
    // Empty access-log falls back to the generic latest label.
    expect(html).toContain('data-description="Latest records"')
    expect(html).toContain('data-testid="team-user-new"')
    expect(html).toContain('to="/settings/team/users/new"')
    expect(html).toContain('data-testid="team-role-new"')
    expect(html).toContain('to="/settings/team/roles/new"')
    expect(html).toContain('data-testid="team-users-search"')
    expect(html).toContain('data-testid="team-roles-search"')
    expect(html).toMatch(/id="users"[\s\S]*data-slot="actions">(?:<!--\[-->)?<a[^>]*data-testid="team-user-new"[^>]*><\/a>(?:<!--\]-->)?<\/div>(?:<!--\[-->)?<div class="border-b border-default px-\(--liwan-card-pad\) py-2\.5"[\s\S]*placeholder="Search by name or username across 12 users…"[\s\S]*data-testid="team-users-search"/)
    expect(html).toMatch(/id="roles"[\s\S]*data-slot="actions">(?:<!--\[-->)?<a[^>]*data-testid="team-role-new"[^>]*><\/a>(?:<!--\]-->)?<\/div>(?:<!--\[-->)?<div class="border-b border-default px-\(--liwan-card-pad\) py-2\.5"[\s\S]*placeholder="Search by role name across 8 roles…"[\s\S]*data-testid="team-roles-search"/)
    expect(html).toMatch(/id="branches"[\s\S]*data-slot="settings-nav-list"[\s\S]*data-slot="settings-nav-row"[^>]*data-testid="team-branches-configure"[^>]*to="\/settings\/team\/branches"/)
  })

  it('falls back to generic search placeholders when totals are zero', async () => {
    const html = await renderTeam({ usersData: { items: [], total: 0 }, rolesData: { items: [], total: 0 } })
    expect(html).toMatch(/placeholder="access\.users\.filters\.searchNameLogin"[\s\S]*data-testid="team-users-search"/)
    expect(html).toMatch(/placeholder="access\.roles\.filters\.search"[\s\S]*data-testid="team-roles-search"/)
  })

  it('gives both healthcare branch switches to the healthcare settings manager only', async () => {
    const manager = await renderTeam({ capabilities: ['healthcare.settings.manage'] })
    expect(manager).toContain('data-switch="healthcare /api/v1/healthcare/branch-strictness read=true edit=true"')
    expect(manager).toContain('data-switch="healthcare_records /api/v1/healthcare/records/branch-strictness read=true edit=true"')
    const other = await renderTeam({ capabilities: ['access.users.read', 'hr.employees.manage'] })
    expect(other).toContain('data-switch="healthcare /api/v1/healthcare/branch-strictness read=false edit=false"')
    expect(other).toContain('data-switch="healthcare_records /api/v1/healthcare/records/branch-strictness read=false edit=false"')
  })

  it('hides create actions when the viewer lacks grant/manage capabilities', async () => {
    const html = await renderTeam({ capabilities: ['access.users.read', 'access.roles.read', 'access.audit.read'] })
    expect(html).not.toContain('data-testid="team-user-new"')
    expect(html).not.toContain('data-testid="team-role-new"')
  })
})
