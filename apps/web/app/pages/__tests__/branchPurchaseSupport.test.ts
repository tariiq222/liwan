import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import { isRootCompanySession, isVendorSupportSession } from '../../utils/customerCapabilities'

// The branches settings page over a session that holds every capability: only the role and the commercial mode differ.
const box = Vue.defineComponent({ setup: (_, { slots, attrs }) => () => Vue.h('div', { 'data-testid': attrs['data-testid'] }, slots.default?.()) })
const nothing = Vue.defineComponent({ render: () => null })
const query = () => ({ data: Vue.ref(undefined), error: Vue.ref(null), isLoading: Vue.ref(false), refetch: async () => undefined })

function render(role: string, mode: 'saas' | 'non_saas') {
  const me = { is_root_company: true, id: 7, role, company: { id: 1 }, read_only: false, commercial: { mode } }
  return renderShared(resolve(import.meta.dirname, '../settings/team/branches.vue'), {}, {}, {
    routePath: '/settings/team/branches',
    globals: { useMe: () => ({ me: Vue.ref(me) }), useAccess: () => ({ can: () => true }) },
    modules: {
      '@/components/access/branches/BranchPolicyCard.vue': { __esModule: true, default: nothing },
      '@/components/access/branches/BranchPresetCard.vue': { __esModule: true, default: nothing },
      '@/components/access/branches/BranchMembersCard.vue': { __esModule: true, default: nothing },
      '@/composables/useApi': { ApiError: class extends Error {} },
      '@/utils/customerCapabilities': { isRootCompanySession },
      '@/composables/useAdminRoles': { useAdminRoles: query },
      '@/composables/useMemberships': { useMembershipBranches: query },
      '@/composables/useBranchAccess': { useBranchPolicy: query, useBranchSeats: query },
      '@/composables/useSubscription': { useCustomerCapabilities: () => ({ vendorSupport: Vue.computed(() => isVendorSupportSession(me)) }) },
    },
    stubs: {
      SharedSettingsPage: box, SharedPageHeader: nothing, SharedPageState: box, SharedRecordSection: box, SharedForbiddenState: nothing, NuxtPage: nothing,
      SubscriptionSupportNotice: Vue.defineComponent({ setup: () => () => Vue.h('i', { 'data-support-notice': '' }) }),
    },
  })
}

const BUY = 'href="/subscription/branches/new"'
const CREATE = 'href="/settings/team/branches/new"'

describe('adding a branch from the settings page', () => {
  it('sells a branch to the administrator of a SaaS workspace', async () => {
    const html = await render('admin', 'saas')
    expect(html).toContain(BUY); expect(html).not.toContain(CREATE); expect(html).not.toContain('data-support-notice')
  })
  it('gives vendor support the reason in place of the purchase, and no free branch instead', async () => {
    const html = await render('vendor', 'saas')
    expect(html).toContain('data-support-notice'); expect(html).not.toContain(BUY)
    expect(html).not.toContain(CREATE); expect(html).not.toContain('data-testid="branch-create"')
  })
  it.each(['admin', 'vendor'])('leaves creating a branch as it was where nothing is bought (%s)', async (role) => {
    const html = await render(role, 'non_saas')
    expect(html).toContain(CREATE); expect(html).not.toContain(BUY); expect(html).not.toContain('data-support-notice')
  })
})
