import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, pageStateStub, renderShared } from '@liwan/ui/test/helpers/renderShared'

const teamFile = resolve(import.meta.dirname, '../SetupTeamStep.vue')

const member = (id: number, name: string, isProtected = false) => ({
  id, name, login: `${name}@example.com`, active: true, protected: isProtected, invitation: null, assignments: [],
})

const query = (data: unknown) => ({
  data: Vue.ref(data), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn(),
})

const badge = Vue.defineComponent({
  props: { label: { type: String, default: '' } },
  setup: props => () => Vue.h('span', props.label),
})

function renderStep(items: ReturnType<typeof member>[]) {
  return renderShared(teamFile, {}, {}, {
    stubs: { ...DEFAULT_STUBS, SharedPageState: pageStateStub, SharedPersonAvatar: badge, SharedStatusBadge: badge },
    globals: {
      useAccess: () => ({ can: (key: string) => key === 'access.users.read' }),
      useMe: () => ({ me: Vue.ref({ company: { id: 1 } }) }),
    },
    modules: {
      '@/composables/useAdminRoles': { useAdminRoles: () => query({ items: [], total: 0 }) },
      '@/composables/useAdminUsers': {
        useAdminUsers: () => query({ items, total: items.length }),
        useAdminUserSeats: () => query(undefined),
        useGrantAdminAccount: () => ({ mutateAsync: vi.fn(), isPending: Vue.ref(false) }),
      },
      '@/utils/accessErrors': { accessErrorMessage: () => 'error' },
    },
  })
}

describe('SetupTeamStep', () => {
  it('lists the customer members without the protected Liwan account', async () => {
    const html = await renderStep([member(1, 'sara'), member(2, 'liwan-team', true), member(3, 'omar')])
    expect(html.match(/data-testid="setup-team-member-row"/g)).toHaveLength(2)
    expect(html).toContain('sara@example.com')
    expect(html).toContain('omar@example.com')
    expect(html).not.toContain('liwan-team')
  })

  it('shows the empty text when only the Liwan account exists', async () => {
    const html = await renderStep([member(2, 'liwan-team', true)])
    expect(html).not.toContain('setup-team-member-row')
    expect(html).toContain('setup.team.empty')
  })
})
