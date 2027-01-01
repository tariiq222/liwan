import { resolve } from 'node:path'
import * as Vue from 'vue'
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer, type HostNode } from '@liwan/ui/test/helpers/hostRenderer'
import { useSettingsForm } from '../../../../composables/settings/useSettingsForm'
import { branchPickerRoles } from '../branchRoles'

type BranchMode = 'isolated' | 'delegated' | 'inherited'
type BranchItem = { id: number; name: string; inherit: boolean; role_ids: number[] }

const roles = [
  { id: 1, key: 'hr_manager', name: { ar: 'مدير الموارد البشرية', en: 'HR manager' }, company_id: null, active: true, offered: true },
  { id: 2, key: 'crm_manager', name: { ar: 'مدير المبيعات', en: 'CRM manager' }, company_id: null, active: true, offered: false },
  { id: 3, key: 'finance_manager', name: { ar: 'مدير المالية', en: 'Finance manager' }, company_id: null, active: true, offered: false },
]

const makePolicy = (mode: BranchMode, branches: BranchItem[]) => ({
  version: 'b1-v1',
  mode,
  preset: branches.length ? 'independent_branches' : 'single_company',
  strict_scopes: [],
  branches,
  roles,
})

function findAllNodes(node: HostNode, predicate: (n: HostNode) => boolean): HostNode[] {
  const found: HostNode[] = []
  if (predicate(node)) found.push(node)
  for (const child of node.children) found.push(...findAllNodes(child, predicate))
  return found
}

const cardStub = Vue.defineComponent({
  inheritAttrs: false,
  props: ['id', 'title', 'description', 'canEdit'],
  setup: (props, { slots }) => () => Vue.h('section', { 'data-card': props.id }, slots.default?.()),
})
const passthrough = Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, slots.default?.()),
})
const selectStub = Vue.defineComponent({
  props: ['modelValue', 'items', 'disabled'],
  emits: ['update:modelValue'],
  setup: (props, { emit }) => () => Vue.h('select', {
    'data-mode': props.modelValue,
    onChange: (value: BranchMode) => emit('update:modelValue', value),
  }),
})
const emptyStub = Vue.defineComponent({
  props: { title: String, compact: Boolean },
  setup: props => () => Vue.h('p', { 'data-empty-state': props.title, 'data-compact': props.compact }, props.title),
})
const checkboxStub = Vue.defineComponent({
  props: ['modelValue', 'label', 'disabled'],
  setup: props => () => Vue.h('input', { type: 'checkbox', 'aria-label': props.label, checked: props.modelValue, disabled: props.disabled }),
})
const alertStub = Vue.defineComponent({ props: ['title'], setup: props => () => Vue.h('aside', props.title) })

const stubs = {
  ...DEFAULT_STUBS,
  SharedSettingsCard: cardStub,
  SharedEmptyState: emptyStub,
  SharedSubCard: passthrough,
  UFormField: passthrough,
  USelect: selectStub,
  UCheckbox: checkboxStub,
  UAlert: alertStub,
}

const globals = {
  useI18n: () => ({ t: (key: string) => key, locale: Vue.ref('ar') }),
  useHydrated: () => Vue.ref(true),
}

function mountPolicyCard(policyValue: ReturnType<typeof makePolicy>) {
  const mutateAsync = vi.fn(async () => policyValue)
  const branchRoleAssignments = loadShared(resolve(import.meta.dirname, '../BranchRoleAssignments.vue'), { globals })
  const component = loadShared(resolve(import.meta.dirname, '../BranchPolicyCard.vue'), {
    globals,
    modules: {
      '@/components/access/branches/BranchRoleAssignments.vue': { __esModule: true, default: branchRoleAssignments },
      '@/components/access/branches/branchRoles': { branchPickerRoles },
      '@/composables/settings/useSettingsForm': { useSettingsForm },
      '@/utils/accessErrors': { accessSaveError: (error: unknown) => error },
      '@/composables/useBranchAccess': { useUpdateBranchPolicy: () => ({ mutateAsync, isPending: Vue.ref(false) }) },
    },
  })
  const app = hostRenderer.createApp({
    render: () => Vue.h(component, { policy: policyValue, reloadPolicy: async () => policyValue }),
  })
  for (const [name, stub] of Object.entries(stubs)) app.component(name, stub)
  const root = createHostNode()
  app.mount(root)
  const emptyStates = () => findAllNodes(root, n => n.props['data-empty-state'] === 'access.branches.empty')
  const currentMode = () => findNode(root, n => n.type === 'select')!.props['data-mode']
  const fieldset = () => findNode(root, n => n.type === 'fieldset')
  const selectMode = async (mode: BranchMode) => {
    const select = findNode(root, n => n.type === 'select')!
    ;(select.props.onChange as (value: BranchMode) => void)(mode)
    await Vue.nextTick()
  }
  return { app, root, emptyStates, currentMode, fieldset, selectMode }
}

describe('BranchPolicyCard', () => {
  beforeAll(() => {
    vi.stubGlobal('useI18n', globals.useI18n)
  })
  afterAll(() => {
    vi.unstubAllGlobals()
  })

  it.each(['delegated', 'isolated', 'inherited'] as const)(
    'shows the empty-branches state exactly once in %s mode when the company has no branches',
    (mode) => {
      const view = mountPolicyCard(makePolicy(mode, []))
      try {
        expect(view.emptyStates()).toHaveLength(1)
        expect(view.emptyStates()[0]!.props['data-compact']).toBe(true)
      } finally {
        view.app.unmount()
      }
    },
  )

  it('keeps a single empty-branches state when switching modes without branches', async () => {
    const view = mountPolicyCard(makePolicy('delegated', []))
    try {
      expect(view.currentMode()).toBe('delegated')
      expect(view.fieldset()).toBeUndefined()
      expect(view.emptyStates()).toHaveLength(1)

      await view.selectMode('inherited')
      expect(view.currentMode()).toBe('inherited')
      expect(view.fieldset()).toBeDefined()
      expect(view.emptyStates()).toHaveLength(1)

      await view.selectMode('isolated')
      expect(view.currentMode()).toBe('isolated')
      expect(view.fieldset()).toBeUndefined()
      expect(view.emptyStates()).toHaveLength(1)
    } finally {
      view.app.unmount()
    }
  })

  it('lists a role of a closed application only while a saved branch holds it, and never grants it in another branch', () => {
    const view = mountPolicyCard(makePolicy('inherited', [
      { id: 2, name: 'فرع جدة', inherit: true, role_ids: [2] }, { id: 3, name: 'فرع الرياض', inherit: true, role_ids: [] },
    ]))
    try {
      const boxes = findAllNodes(view.root, n => n.type === 'input' && n.props['aria-label'] !== 'access.branches.inherit')
      expect(boxes.map(box => [box.props['aria-label'], box.props.checked, box.props.disabled])).toEqual([
        ['مدير الموارد البشرية', false, false], ['مدير المبيعات', true, false],
        ['مدير الموارد البشرية', false, false], ['مدير المبيعات', false, true],
      ])
    } finally {
      view.app.unmount()
    }
  })

  it.each(['delegated', 'isolated', 'inherited'] as const)(
    'hides the empty-branches state in %s mode when branches exist',
    (mode) => {
      const view = mountPolicyCard(makePolicy(mode, [{ id: 2, name: 'فرع جدة', inherit: true, role_ids: [1] }]))
      try {
        expect(view.emptyStates()).toHaveLength(0)
      } finally {
        view.app.unmount()
      }
    },
  )
})
