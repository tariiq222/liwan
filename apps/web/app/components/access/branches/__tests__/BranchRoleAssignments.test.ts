import { resolve } from 'node:path'
import { loadShared } from '@liwan/ui/test/helpers/renderShared'
import { describe, expect, it, vi } from 'vitest'
import { createSSRApp, defineComponent, h, ref, nextTick } from 'vue'
import { renderToString } from 'vue/server-renderer'
import BranchRoleAssignments from '../BranchRoleAssignments.vue'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'

const locale = ref('ar')
vi.stubGlobal('useI18n', () => ({ locale, t: (key: string) => key }))
const branches = [{ id: 2, name: 'الرياض', inherit: false, role_ids: [7] }]
const roles = [{ id: 7, key: 'finance_reader', name: { ar: 'قارئ المالية', en: 'Finance reader' } }]
async function render(inherited: boolean, disabled = false, roleOptions: Array<{ id: number; key: string; name: { ar: string; en: string | null }; company_id?: number | null }> = roles) {
  const app = createSSRApp({ render: () => h(BranchRoleAssignments, { modelValue: branches, roles: roleOptions, inherited, disabled }) })
  app.component('SharedSubCard', defineComponent({ setup: (_, { slots }) => () => h('section', slots.default?.()) }))
  app.component('SharedEmptyState', defineComponent({ setup: () => () => h('p') }))
  app.component('UCheckbox', defineComponent({ props: ['modelValue', 'label', 'disabled'], setup: props => () => h('input', { type: 'checkbox', 'aria-label': props.label, checked: props.modelValue, disabled: props.disabled }) }))
  return renderToString(app)
}

describe('branch role assignments', () => {
  it.each([
    ['disabled role', { active: false }, 'access.roles.disabledExistingAssignments'],
    ['role of a closed application', { active: true, offered: false }, 'access.roles.closedApplication'],
  ])('keeps an existing grant of a %s removable in its branch and never grants it in another', async (_name, state, description) => {
    const model = ref([{ id: 2, name: 'Branch', role_ids: [7] }, { id: 3, name: 'Other branch', role_ids: [] as number[] }])
    const app = hostRenderer.createApp({ render: () => h(loadShared(resolve(import.meta.dirname, '../BranchRoleAssignments.vue')), {
      modelValue: model.value, roles: [{ ...roles[0]!, ...state }],
      'onUpdate:modelValue': (value: typeof model.value) => { model.value = value },
    }) })
    app.component('SharedSubCard', defineComponent({ setup: (_, { slots }) => () => h('section', slots.default?.()) }))
    app.component('UCheckbox', defineComponent({ props: ['modelValue', 'label', 'description', 'disabled'], emits: ['update:modelValue'], setup: (props, { emit }) => () => h('input', {
      checked: props.modelValue, disabled: props.disabled, 'aria-description': props.description, onChange: () => emit('update:modelValue', !props.modelValue),
    }) }))
    const root = createHostNode()
    app.mount(root)
    try {
      const branch = (name: string) => findNode(root, node => node.type === 'section' && !!findNode(node, child => child.text === name))!
      const checkbox = (name = 'Branch') => findNode(branch(name), node => node.type === 'input')!
      expect(checkbox().props['aria-description']).toBe(description)
      expect([checkbox('Other branch').props.checked, checkbox('Other branch').props.disabled]).toEqual([false, true])
      expect(checkbox().props.checked).toBe(true)
      expect(checkbox().props.disabled).toBe(false)
      ;(checkbox().props.onChange as () => void)()
      await nextTick()
      expect(model.value[0]!.role_ids).toEqual([])
      expect(checkbox().props.checked).toBe(false)
      expect(checkbox().props.disabled).toBe(true)
    } finally { app.unmount() }
  })
  it('shows global and own-branch roles without exposing another branch role', async () => {
    const html = await render(false, false, [...roles,
      { id: 8, key: 'other_branch', name: { ar: 'Other branch role', en: 'Other branch role' }, company_id: 3 },
      { id: 9, key: 'own_branch', name: { ar: 'Own branch role', en: 'Own branch role' }, company_id: 2 },
    ])
    expect(html).toContain('Own branch role')
    expect(html).not.toContain('Other branch role')
  })
  it('disables inherited role editing on a branch that opted out while retaining its saved configuration', async () => {
    const html = await render(true)
    expect(html).toContain('<fieldset disabled')
    expect(html).toContain('aria-label="قارئ المالية" checked')
    expect(html).toContain('access.branches.inherit')
    expect(branches[0]?.role_ids).toEqual([7])
  })
  it('allows explicit delegation independently of the inheritance switch', async () => {
    const html = await render(false)
    expect(html).not.toContain('<fieldset disabled')
    expect(html).not.toContain('access.branches.inherit')
  })
  it('disables every control while the caller is loading and respects English labels', async () => {
    locale.value = 'en'
    const html = await render(true, true)
    expect(html).toContain('aria-label="Finance reader" checked disabled')
    expect(html).toContain('<fieldset disabled')
    locale.value = 'ar'
  })
})
