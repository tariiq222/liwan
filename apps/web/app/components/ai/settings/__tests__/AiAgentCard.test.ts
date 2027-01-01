import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { mutation, setupSfc } from '../../../access/__tests__/sfcSetup'

const role = (id: number, name: string, over = {}) => ({ id, key: name, name: { ar: name, en: name }, active: true, assignable: true, ...over })
const agent = (role_ids: number[]) => ({ key: 'pmo', role_ids, tools: [], enabled: true, read_only: false, memory: true, memory_fixed: false, name: { ar: '', en: '' }, description: { ar: '', en: '' } })

function card(props: { agent: ReturnType<typeof agent>; roles: ReturnType<typeof role>[] | null }, details?: ReturnType<typeof role>[]) {
  let asked!: Vue.Ref<number[]>
  const { state } = setupSfc(resolve(import.meta.dirname, '../AiAgentCard.vue'), { ...props, reloadAgents: vi.fn() }, {
    useAccess: () => ({ can: () => true }), useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(undefined) }), useToast: () => ({ add: vi.fn() }),
    useSaveAiAgent: () => mutation(vi.fn()), useAdminRoleDetails: (ids: Vue.Ref<number[]>) => { asked = ids; return { data: Vue.ref(details) } },
    useSettingsForm: ({ source, read }: { source: () => unknown; read: (value: unknown) => unknown }) => ({ draft: Vue.ref(read(source())), state: Vue.ref({ saving: false, reloading: false }), save: vi.fn(), revert: vi.fn(), reload: vi.fn() }),
  })
  return { items: state.roleItems.value, asked: Vue.unref(asked) }
}

describe('the roles an agent is limited to', () => {
  const offered = [role(4, 'employee'), role(5, 'locked', { assignable: false })]

  it('stay in the list by name when the catalog no longer offers them', () => {
    const { items, asked } = card({ agent: agent([4, 7]), roles: offered }, [role(7, 'hr_manager')])
    expect(asked).toEqual([7])
    expect(items).toEqual([{ value: 4, label: 'employee' }, { value: 7, label: 'hr_manager' }])
  })

  it('never leave the field empty while the name is unread', () => {
    expect(card({ agent: agent([7]), roles: offered }).items).toContainEqual({ value: 7, label: 'access.roles.unlistedRole' })
  })

  it('ask for nothing without a loaded catalog', () => {
    expect(card({ agent: agent([7]), roles: [] }).asked).toEqual([])
    expect(card({ agent: agent([7]), roles: null })).toEqual({ items: [], asked: [] })
  })
})
